import datetime
import random
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

import config
from database.models import Character, User, WinterBoss, WinterEventProgress

IST_TZ = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def get_ist_now() -> datetime.datetime:
    """Return current datetime in IST (UTC+5:30)."""
    return datetime.datetime.now(IST_TZ)


def is_privileged_tester(user_id: Optional[int]) -> bool:
    """Return True if user is an Owner, Co-Owner, or Developer."""
    if not user_id:
        return False
    privileged = set(
        getattr(config, "OWNER_IDS", [])
        + getattr(config, "COOWNER_IDS", [])
        + getattr(config, "DEVELOPER_IDS", [])
    )
    return user_id in privileged


def is_premium_user(user: Optional[User]) -> bool:
    """Return True if user has active VIP/Premium status or is Owner/Co-Owner/Developer."""
    if not user:
        return False
    if is_privileged_tester(user.user_id):
        return True
    return bool(user.premium_until and user.premium_until > datetime.datetime.utcnow())


def is_winter_event_active(now: Optional[datetime.datetime] = None, user_id: Optional[int] = None) -> bool:
    """Return True if the Winter Event is enabled and within Dec 1 - Dec 25 (or user is Owner/Co-Owner/Developer)."""
    from utils.settings import get_winter_event_enabled
    if not get_winter_event_enabled():
        return False
    if is_privileged_tester(user_id):
        return True
    now = now or get_ist_now()
    return (
        now.month == config.WINTER_EVENT_MONTH
        and config.WINTER_EVENT_START_DAY <= now.day <= config.WINTER_EVENT_END_DAY
    )


def is_blizzard_active(now: Optional[datetime.datetime] = None, user_id: Optional[int] = None) -> bool:
    """Return True during Blizzard Hours (weekends or Dec 24-25)."""
    now = now or get_ist_now()
    if not is_winter_event_active(now, user_id=user_id):
        return False
    return now.weekday() >= 5 or now.day in (24, 25)


def get_event_day(now: Optional[datetime.datetime] = None, user_id: Optional[int] = None) -> Optional[int]:
    """Return the current event day (1..25) or 1 for privileged testers outside Dec 1-25."""
    now = now or get_ist_now()
    if not is_winter_event_active(now, user_id=user_id):
        return None
    if now.month == config.WINTER_EVENT_MONTH and config.WINTER_EVENT_START_DAY <= now.day <= config.WINTER_EVENT_END_DAY:
        return now.day
    return 1


async def get_or_create_winter_progress(db: AsyncSession, user_id: int) -> WinterEventProgress:
    """Fetch or create a user's WinterEventProgress record."""
    stmt = select(WinterEventProgress).where(WinterEventProgress.user_id == user_id)
    res = await db.execute(stmt)
    progress = res.scalar_one_or_none()
    if not progress:
        progress = WinterEventProgress(user_id=user_id)
        db.add(progress)
        await db.flush()
    return progress


async def award_snowflakes(
    db: AsyncSession,
    user: User,
    base_amount: int,
    apply_blizzard: bool = True,
    apply_vip: bool = True,
) -> int:
    """Award Snowflakes to a user (with Blizzard 2x and VIP 1.5x multipliers) and update WinterEventProgress."""
    if base_amount <= 0:
        return 0
    amount = base_amount * 2 if (apply_blizzard and is_blizzard_active(user_id=user.user_id)) else base_amount
    if apply_vip and is_premium_user(user):
        amount = int(round(amount * 1.5))
    user.snowflakes = (user.snowflakes or 0) + amount
    progress = await get_or_create_winter_progress(db, user.user_id)
    progress.snowflakes_earned = (progress.snowflakes_earned or 0) + amount
    return amount


async def get_random_character_by_rarity(db: AsyncSession, rarity_name: str) -> Optional[Character]:
    """Pick a random character matching rarity_name (case-insensitive)."""
    stmt = (
        select(Character)
        .where(Character.rarity.ilike(rarity_name))
        .order_by(func.random())
        .limit(1)
    )
    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def roll_winter_box_character(db: AsyncSession, frost_box: bool = False) -> Optional[Character]:
    """Roll a character for a Winter Mystery Box or Frost Mythical Box."""
    if frost_box:
        table = [("Winter", 50), ("Mythical", 15), ("Legendary", 20), ("Epic", 15)]
    else:
        table = [("Winter", 25), ("Legendary", 15), ("Epic", 30), ("Rare", 30)]

    rarities = [r for r, _ in table]
    weights = [w for _, w in table]
    chosen = random.choices(rarities, weights=weights, k=1)[0]

    char = await get_random_character_by_rarity(db, chosen)
    if char:
        return char

    # Fallback through the remaining tiers, then any character
    for fallback_rarity in ["Winter", "Mythical", "Legendary", "Epic", "Rare", "Common"]:
        char = await get_random_character_by_rarity(db, fallback_rarity)
        if char:
            return char

    res = await db.execute(select(Character).order_by(func.random()).limit(1))
    return res.scalar_one_or_none()


def sync_daily_quest_date(progress: WinterEventProgress, today_str: Optional[str] = None) -> None:
    """Reset daily Winter Quest counters if the IST date has changed."""
    today_str = today_str or get_ist_now().strftime("%Y-%m-%d")
    if progress.daily_quest_date != today_str:
        progress.daily_quest_date = today_str
        progress.daily_catches = 0
        progress.daily_boss_hits = 0
        progress.daily_quest_claimed = False


FINAL_BOSS_LEVEL = 15


def _boss_spec_for_level(level: int) -> tuple[str, int]:
    tiers = {
        1: ("Frost Goblin King", 15000),
        2: ("Ice Dragon Boreas", 30000),
        3: ("The Frost King", 50000),
        FINAL_BOSS_LEVEL: ("Eternal Frost Overlord (Final Boss)", 500000),
    }
    if level in tiers:
        return tiers[level]
    return (f"Awakened Frost Emperor Lv.{level}", 50000 + (level - 3) * 25000)


async def spawn_next_winter_boss(db: AsyncSession, level: int) -> WinterBoss:
    """Create a new WinterBoss at the given tier level."""
    name, max_hp = _boss_spec_for_level(level)
    boss = WinterBoss(level=level, name=name, max_hp=max_hp, current_hp=max_hp)
    db.add(boss)
    await db.flush()
    return boss


async def get_or_create_winter_boss(db: AsyncSession) -> WinterBoss:
    """Fetch the current active WinterBoss or spawn the next tier."""
    stmt = select(WinterBoss).order_by(WinterBoss.id.desc()).limit(1)
    res = await db.execute(stmt)
    boss = res.scalar_one_or_none()
    if not boss:
        return await spawn_next_winter_boss(db, 1)
    return boss
