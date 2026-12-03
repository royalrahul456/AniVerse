import datetime
import json
import random
from typing import Dict, List, Optional, Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from database.models import BotSetting, Character

IST_OFFSET = datetime.timedelta(hours=5, minutes=30)

EXCLUDED_VIP_SHOP_RARITIES = {
    "common",
    "rare",
    "epic",
    "legendary",
    "mythical",
    "velora",
    "iconic",
    "divine",
}

VIP_SHOP_RARITY_PRICES: Dict[str, int] = {
    "summer": 40000,
    "rainy": 40000,
    "festival": 45000,
    "halloween": 50000,
    "winter": 50000,
    "special edition": 65000,
    "limited edition": 75000,
    "amv": 100000,
    "expensive": 100000,
    "v.i.p": 150000,
    "vip": 150000,
}
DEFAULT_VIP_SHOP_PRICE = 50000
VIP_SHOP_SLOTS = 5


def get_vip_shop_cycle_info(now_utc: Optional[datetime.datetime] = None) -> Tuple[str, str]:
    """Returns (cycle_date_key, time_until_next_refresh_str) using daily 5:00 AM IST reset."""
    now_utc = now_utc or datetime.datetime.utcnow()
    now_ist = now_utc + IST_OFFSET
    shifted = now_ist - datetime.timedelta(hours=5)
    cycle_key = shifted.strftime("%Y-%m-%d")

    next_refresh_ist = (shifted.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1, hours=5))
    remaining = next_refresh_ist - now_ist
    total_secs = max(0, int(remaining.total_seconds()))
    hours, rem = divmod(total_secs, 3600)
    minutes, _ = divmod(rem, 60)
    return cycle_key, f"{hours}h {minutes}m"


def is_eligible_vip_shop_rarity(rarity: Optional[str]) -> bool:
    if not rarity:
        return False
    return rarity.strip().lower() not in EXCLUDED_VIP_SHOP_RARITIES


def get_vip_shop_price(rarity: Optional[str]) -> int:
    if not rarity:
        return DEFAULT_VIP_SHOP_PRICE
    return VIP_SHOP_RARITY_PRICES.get(rarity.strip().lower(), DEFAULT_VIP_SHOP_PRICE)


async def get_daily_vip_shop_characters(db: AsyncSession) -> List[Character]:
    """Returns the 5 daily VIP Shop characters (rotated daily at 5:00 AM IST, persisted in bot_settings)."""
    cycle_key, _ = get_vip_shop_cycle_info()

    res = await db.execute(select(BotSetting).where(BotSetting.key == "vip_shop_rotation"))
    setting = res.scalar_one_or_none()
    char_ids: List[int] = []

    if setting and setting.value:
        try:
            payload = json.loads(setting.value)
            if payload.get("cycle") == cycle_key and isinstance(payload.get("char_ids"), list):
                char_ids = [int(x) for x in payload["char_ids"]]
        except Exception:
            char_ids = []

    if char_ids:
        c_res = await db.execute(select(Character).where(Character.id.in_(char_ids)))
        found = {c.id: c for c in c_res.scalars().all() if is_eligible_vip_shop_rarity(c.rarity)}
        ordered = [found[cid] for cid in char_ids if cid in found]
        if ordered:
            return ordered

    all_res = await db.execute(select(Character))
    eligible = [c for c in all_res.scalars().all() if is_eligible_vip_shop_rarity(c.rarity)]
    if not eligible:
        return []

    sample_count = min(VIP_SHOP_SLOTS, len(eligible))
    chosen = random.sample(eligible, sample_count)
    new_ids = [c.id for c in chosen]
    new_val = json.dumps({"cycle": cycle_key, "char_ids": new_ids})

    if setting:
        setting.value = new_val
        setting.updated_at = datetime.datetime.utcnow()
    else:
        db.add(BotSetting(key="vip_shop_rotation", value=new_val))
    await db.commit()
    return chosen


async def get_vip_shop_purchased_ids(db: AsyncSession, user_id: int) -> List[int]:
    """Returns list of character IDs already bought by this user in the current daily VIP Shop cycle."""
    cycle_key, _ = get_vip_shop_cycle_info()
    res = await db.execute(select(BotSetting).where(BotSetting.key == "vip_shop_purchases"))
    setting = res.scalar_one_or_none()
    if not setting or not setting.value:
        return []
    try:
        payload = json.loads(setting.value)
        if payload.get("cycle") != cycle_key:
            return []
        return [int(x) for x in payload.get("users", {}).get(str(user_id), [])]
    except Exception:
        return []


async def record_vip_shop_purchase(db: AsyncSession, user_id: int, char_id: int) -> None:
    """Records a VIP Shop character purchase for the current daily cycle."""
    cycle_key, _ = get_vip_shop_cycle_info()
    res = await db.execute(select(BotSetting).where(BotSetting.key == "vip_shop_purchases"))
    setting = res.scalar_one_or_none()

    payload = {"cycle": cycle_key, "users": {}}
    if setting and setting.value:
        try:
            existing = json.loads(setting.value)
            if existing.get("cycle") == cycle_key and isinstance(existing.get("users"), dict):
                payload = existing
        except Exception:
            pass

    user_list = payload["users"].setdefault(str(user_id), [])
    if char_id not in user_list:
        user_list.append(char_id)

    new_val = json.dumps(payload)
    if setting:
        setting.value = new_val
        setting.updated_at = datetime.datetime.utcnow()
    else:
        db.add(BotSetting(key="vip_shop_purchases", value=new_val))
