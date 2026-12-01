import datetime
import random
import time
from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

import config
from database.models import BotAdmin, Character, User, UserCharacter, WinterBoss, WinterEventProgress
from handlers.start import get_or_create_user
from utils.emojis import get_emoji
from utils.formatters import escape_html, format_blockquote, get_rarity_emoji
from utils.settings import get_winter_event_enabled, set_winter_event_enabled
from utils.winter import (
    FINAL_BOSS_LEVEL,
    award_snowflakes,
    get_event_day,
    get_ist_now,
    get_or_create_winter_boss,
    get_or_create_winter_progress,
    get_random_character_by_rarity,
    is_blizzard_active,
    is_premium_user,
    is_winter_event_active,
    roll_winter_box_character,
    spawn_next_winter_boss,
    sync_daily_quest_date,
)

router = Router()

SNOWBALL_DAILY_LIMIT = 5
SANTA_DAILY_LIMIT = 3
SANTA_GOLD_COST = 300
BOSS_COOLDOWN_SECONDS = 3600  # 1 hour

WINTER_SHOP_ITEMS = {
    "box_normal": {
        "name": "Winter Mystery Box",
        "emoji": "🎁",
        "cost": 20000,
        "currency": "coins",
        "desc": "Rolls Rare / Epic / Legendary / Winter character",
    },
    "box_frost": {
        "name": "Frost Mythical Box",
        "emoji": "🧊",
        "cost": 2000,
        "desc": "High Winter (50%) & Mythical (15%) chance!",
    },
    "tag_frostborn": {
        "name": "Tag: ❄️ Frostborn",
        "emoji": "🏷️",
        "cost": 2000,
        "tag": "❄️ Frostborn",
        "desc": "Equips the limited ❄️ Frostborn profile tag",
    },
    "tag_santa": {
        "name": "Tag: 🎅 Santa's Ace",
        "emoji": "🏷️",
        "cost": 2000,
        "tag": "🎅 Santa's Ace",
        "desc": "Equips the limited 🎅 Santa's Ace profile tag",
    },
    "tag_sovereign": {
        "name": "Tag: 👑 Winter Sovereign",
        "emoji": "🏷️",
        "cost": 2000,
        "tag": "👑 Winter Sovereign",
        "desc": "Equips the limited 👑 Winter Sovereign profile tag",
    },
    "gold_pouch": {
        "name": "150 Gold Pouch",
        "emoji": "🪙",
        "cost": 10,
        "desc": "Convert 10 ❄️ Snowflakes into 150 🪙 Gold",
    },
}


def _advent_reward_for_day(day: int) -> dict:
    """Return reward specification for Advent Calendar day 1..25."""
    milestones = {
        1: {"gold": 500, "snowflakes": 25, "boxes": 0, "rarity": None, "tag": None, "label": "Kickoff Bonus!"},
        5: {"gold": 300, "snowflakes": 50, "boxes": 1, "rarity": None, "tag": None, "label": "Day 5 Milestone!"},
        10: {"gold": 1000, "snowflakes": 35, "boxes": 0, "rarity": "Rare", "tag": None, "label": "Day 10 Milestone!"},
        15: {"gold": 500, "snowflakes": 75, "boxes": 2, "rarity": None, "tag": None, "label": "Day 15 Milestone!"},
        20: {"gold": 1500, "snowflakes": 50, "boxes": 0, "rarity": "Winter", "tag": None, "label": "Day 20 Milestone!"},
        24: {"gold": 2500, "snowflakes": 100, "boxes": 1, "rarity": None, "tag": None, "label": "Christmas Eve Gift!"},
        25: {"gold": 5000, "snowflakes": 150, "boxes": 1, "rarity": "Winter", "tag": "❄️ Frostborn", "label": "Christmas Finale!"},
    }
    if day in milestones:
        return milestones[day]
    base_gold = 250 + (day * 20)
    base_snow = 15 + (day // 2) * 2
    return {"gold": base_gold, "snowflakes": base_snow, "boxes": 0, "rarity": None, "tag": None, "label": f"Day {day} Gift"}


def _event_inactive_text() -> str:
    return (
        "❄️ <b>AniVerse Frostfall Festival</b>\n\n"
        + format_blockquote(
            "The Winter Event runs from <b>December 1 to December 25</b>!\n"
            "Stay tuned to the official channel for the next seasonal event."
        )
    )


async def _reply_or_edit(event, text: str, reply_markup=None):
    """Safely edit a text message or send a new message if coming from a media message."""
    if isinstance(event, CallbackQuery):
        msg = event.message
        if msg.photo or msg.video or msg.animation:
            try:
                await msg.answer(text, parse_mode="HTML", reply_markup=reply_markup)
            except Exception:
                pass
        else:
            try:
                await msg.edit_text(text, parse_mode="HTML", reply_markup=reply_markup)
            except Exception:
                await msg.answer(text, parse_mode="HTML", reply_markup=reply_markup)
        await event.answer()
    else:
        await event.answer(text, parse_mode="HTML", reply_markup=reply_markup)


async def _send_character_pull(event, char: Character, caption: str, reply_markup=None):
    """Send a character card with its photo when available, falling back to text."""
    target = event.message if isinstance(event, CallbackQuery) else event
    if char.image_url:
        try:
            await target.answer_photo(char.image_url, caption=caption, parse_mode="HTML", reply_markup=reply_markup)
            if isinstance(event, CallbackQuery):
                await event.answer()
            return
        except Exception:
            pass
    await _reply_or_edit(event, caption, reply_markup)


def _hub_keyboard(boxes: int = 0, is_vip: bool = False):
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📅 Advent Calendar", callback_data="winter_advent"),
        InlineKeyboardButton(text="❄️ Winter Claim", callback_data="winter_claim"),
    )
    builder.row(
        InlineKeyboardButton(text="📋 Daily Quests", callback_data="winter_quests"),
        InlineKeyboardButton(text="☃️ Snowball Fight", callback_data="winter_snowball"),
    )
    builder.row(
        InlineKeyboardButton(text="🐉 Frost Boss", callback_data="winter_boss"),
        InlineKeyboardButton(text="🎅 Secret Santa", callback_data="winter_santa"),
    )
    builder.row(
        InlineKeyboardButton(text="🛍️ Winter Shop", callback_data="winter_shop"),
        InlineKeyboardButton(text="🏆 Leaderboard", callback_data="winter_top_snowflakes"),
    )
    if is_vip:
        builder.row(InlineKeyboardButton(text="👑 VIP Daily Gift", callback_data="winter_vip_gift"))
    if boxes > 0:
        builder.row(InlineKeyboardButton(text=f"🎁 Open Mystery Box ({boxes})", callback_data="winter_open_box"))
    return builder.as_markup()


@router.callback_query(F.data == "winter_hub")
@router.message(Command("winter", "event"))
async def cmd_winter_hub(event, db: AsyncSession):
    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    await db.commit()

    now = get_ist_now()
    active = is_winter_event_active(now, user_id=user.user_id)
    day = get_event_day(now, user_id=user.user_id)
    blizzard = is_blizzard_active(now, user_id=user.user_id)

    status_line = (
        f"📅 <b>Event Day:</b> {day}/25 (Dec 1 – Dec 25)"
        if active
        else "⏳ <b>Status:</b> Event runs Dec 1 – Dec 25"
    )
    weather_line = (
        "🌨️ <b>Weather:</b> BLIZZARD ACTIVE! (2× ❄️ Snowflakes)"
        if blizzard
        else "❄️ <b>Weather:</b> Gentle Snowfall (2× on Weekends & Dec 24–25)"
    )

    is_vip = is_premium_user(user)
    vip_line = (
        "\n👑 <b>VIP Perks Active:</b> 1.5× ❄️ Drops • 20% Off Shop • 8 Snowballs • 30m Boss CD\n"
        if is_vip
        else ""
    )

    text = (
        "❄️ <b>AniVerse Frostfall Festival (Dec 1 – 25)</b> 🎄\n\n"
        + format_blockquote(
            f"{status_line}\n"
            f"{weather_line}{vip_line}\n"
            f"❄️ <b>Your Snowflakes:</b> {(user.snowflakes or 0):,}\n"
            f"🎁 <b>Mystery Boxes:</b> {progress.winter_boxes or 0}\n"
            f"☃️ <b>Winter Catches:</b> {user.winter_catches or 0}\n\n"
            "<b>Commands:</b>\n"
            "• <code>/advent</code> — 25-day gift calendar\n"
            "• <code>/winterclaim</code> — Daily free Winter character\n"
            "• <code>/winterquests</code> — Daily quests (+1 🎁 Box)\n"
            "• <code>/snowball</code> — Throw snowballs (5/day, VIP: 8)\n"
            "• <code>/boss</code> &amp; <code>/attack</code> — Multi-tier Frost Boss\n"
            "• <code>/santa</code> — Secret Santa (<code>/santa random</code>)\n"
            "• <code>/wintershop</code> — Spend Snowflakes (VIP: 20% Off)\n"
            "• <code>/vipwinter</code> — Daily VIP Winter Gift\n"
            "• <code>/wintertop</code> — Event Leaderboards"
        )
    )
    await _reply_or_edit(event, text, _hub_keyboard(progress.winter_boxes or 0, is_vip=is_vip))


# ----------------------------------------------------
# 1. 25-DAY ADVENT CALENDAR (/advent)
# ----------------------------------------------------
def _render_advent_grid(claimed_days: list[str], current_day: int) -> str:
    claimed_set = set(claimed_days)
    cells = []
    for d in range(1, 26):
        if str(d) in claimed_set:
            cells.append(f"✅{d:02d}")
        elif d == current_day:
            cells.append(f"🎁{d:02d}")
        else:
            cells.append(f"🔒{d:02d}")
    rows = ["  ".join(cells[i : i + 5]) for i in range(0, 25, 5)]
    return "\n".join(rows)


@router.callback_query(F.data == "winter_advent")
@router.message(Command("advent"))
async def cmd_advent(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    now = get_ist_now()
    day = get_event_day(now, user_id=event.from_user.id) or 1
    today_str = now.strftime("%Y-%m-%d")

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    claimed_days = [d for d in (progress.advent_days or "").split(",") if d.strip()]
    already_claimed = (progress.last_advent_date == today_str) or (str(day) in claimed_days)

    spec = _advent_reward_for_day(day)
    reward_preview = f"+{spec['gold']:,} {config.CURRENCY_EMOJI}  |  +{spec['snowflakes']} ❄️"
    if spec["boxes"]:
        reward_preview += f"  |  +{spec['boxes']}× 🎁 Box"
    if spec["rarity"]:
        reward_preview += f"  |  1× {spec['rarity']} Character"
    if spec["tag"]:
        reward_preview += f"  |  Tag: {spec['tag']}"

    builder = InlineKeyboardBuilder()
    if not already_claimed:
        builder.row(InlineKeyboardButton(text=f"🎁 Claim Day {day} Gift!", callback_data="winter_advent_claim"))
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))

    grid = _render_advent_grid(claimed_days, day)
    status_msg = (
        f"{get_emoji('success')} <b>Already claimed today!</b> Come back tomorrow."
        if already_claimed
        else "✨ <b>Ready to claim!</b> Tap the button below."
    )

    text = (
        f"📅 <b>25-Day Advent Calendar — Day {day}/25</b>\n\n"
        + format_blockquote(
            f"<code>{grid}</code>\n\n"
            f"🎄 <b>{spec['label']}</b>\n"
            f"🎁 <b>Today's Reward:</b> {reward_preview}\n"
            f"📦 <b>Claimed:</b> {len(claimed_days)}/25  |  {status_msg}"
        )
    )
    await _reply_or_edit(event, text, builder.as_markup())


@router.callback_query(F.data == "winter_advent_claim")
async def cb_advent_claim(callback: CallbackQuery, db: AsyncSession):
    if not is_winter_event_active(user_id=callback.from_user.id):
        await callback.answer("Winter Event is not active!", show_alert=True)
        return

    now = get_ist_now()
    day = get_event_day(now, user_id=callback.from_user.id) or 1
    today_str = now.strftime("%Y-%m-%d")

    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    claimed_days = [d for d in (progress.advent_days or "").split(",") if d.strip()]

    if progress.last_advent_date == today_str or str(day) in claimed_days:
        await callback.answer("You already claimed today's Advent gift!", show_alert=True)
        return

    spec = _advent_reward_for_day(day)
    is_vip = is_premium_user(user)
    gold_reward = int(spec["gold"] * 1.5) if is_vip else spec["gold"]
    user.coins += gold_reward
    snow_added = await award_snowflakes(db, user, spec["snowflakes"], apply_blizzard=False, apply_vip=False)
    progress.winter_boxes = (progress.winter_boxes or 0) + spec["boxes"]
    progress.last_advent_date = today_str
    claimed_days.append(str(day))
    progress.advent_days = ",".join(claimed_days)

    bonus_lines = []
    pulled_char = None
    if spec["boxes"]:
        bonus_lines.append(f"🎁 <b>+{spec['boxes']}× Winter Mystery Box</b>")
    if spec["rarity"]:
        pulled_char = await get_random_character_by_rarity(db, spec["rarity"])
        if not pulled_char:
            pulled_char = await roll_winter_box_character(db, frost_box=True)
        if pulled_char:
            db.add(UserCharacter(user_id=user.user_id, character_id=pulled_char.id, nickname=pulled_char.name))
            bonus_lines.append(f"{get_rarity_emoji(pulled_char.rarity)} <b>New Character:</b> {escape_html(pulled_char.name)} ({pulled_char.rarity})")
    if spec["tag"]:
        user.premium_tag = spec["tag"]
        bonus_lines.append(f"🏷️ <b>Tag Unlocked:</b> {spec['tag']}")

    await db.commit()

    extra = ("\n" + "\n".join(bonus_lines)) if bonus_lines else ""
    vip_gold_note = " (👑 1.5× VIP)" if is_vip else ""
    text = (
        f"🎄 <b>Advent Day {day} Claimed!</b>\n\n"
        + format_blockquote(
            f"🪙 <b>+{gold_reward:,} {config.CURRENCY_NAME}</b>{vip_gold_note}\n"
            f"❄️ <b>+{snow_added} Snowflakes</b>"
            f"{extra}\n\n"
            f"📦 <b>Total Claimed:</b> {len(claimed_days)}/25 Days"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    if pulled_char and pulled_char.image_url:
        await _send_character_pull(callback, pulled_char, text, builder.as_markup())
    else:
        await _reply_or_edit(callback, text, builder.as_markup())


# ----------------------------------------------------
# 2. DAILY WINTER QUESTS (/winterquests)
# ----------------------------------------------------
@router.callback_query(F.data == "winter_quests")
@router.message(Command("winterquests", "quests"))
async def cmd_winter_quests(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    now = get_ist_now()
    today_str = now.strftime("%Y-%m-%d")
    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    sync_daily_quest_date(progress, today_str)
    if progress.last_snowball_date != today_str:
        progress.snowball_count = 0
    await db.commit()

    catches = min(3, progress.daily_catches or 0)
    snowballs = min(3, progress.snowball_count or 0)
    boss_hits = min(1, progress.daily_boss_hits or 0)
    all_done = catches >= 3 and snowballs >= 3 and boss_hits >= 1

    q1 = f"{'✅' if catches >= 3 else '⬜'} Catch 3 Characters (<b>{catches}/3</b>)"
    q2 = f"{'✅' if snowballs >= 3 else '⬜'} Throw 3 Snowballs (<b>{snowballs}/3</b>)"
    q3 = f"{'✅' if boss_hits >= 1 else '⬜'} Attack Frost Boss Once (<b>{boss_hits}/1</b>)"

    builder = InlineKeyboardBuilder()
    if progress.daily_quest_claimed:
        status = "✅ <b>Daily Quest Reward Claimed!</b> Come back tomorrow."
    elif all_done:
        status = "🎉 <b>All Quests Complete!</b> Tap below to claim!"
        builder.row(InlineKeyboardButton(text="🎁 Claim Quest Reward!", callback_data="winter_quests_claim"))
    else:
        status = "⏳ Complete all 3 tasks to unlock your daily bonus!"
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))

    text = (
        "📋 <b>Daily Winter Quests</b>\n\n"
        + format_blockquote(
            f"{q1}\n{q2}\n{q3}\n\n"
            f"🎁 <b>Completion Reward:</b> +50 ❄️  |  +500 🪙  |  +1× 🎁 Box\n"
            f"{status}"
        )
    )
    await _reply_or_edit(event, text, builder.as_markup())


@router.callback_query(F.data == "winter_quests_claim")
async def cb_winter_quests_claim(callback: CallbackQuery, db: AsyncSession):
    if not is_winter_event_active(user_id=callback.from_user.id):
        await callback.answer("Winter Event is not active!", show_alert=True)
        return

    now = get_ist_now()
    today_str = now.strftime("%Y-%m-%d")
    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    sync_daily_quest_date(progress, today_str)

    if progress.daily_quest_claimed:
        await callback.answer("Already claimed today!", show_alert=True)
        return

    snowballs = (progress.snowball_count or 0) if progress.last_snowball_date == today_str else 0
    if (progress.daily_catches or 0) < 3 or snowballs < 3 or (progress.daily_boss_hits or 0) < 1:
        await callback.answer("Finish all 3 quests first!", show_alert=True)
        return

    progress.daily_quest_claimed = True
    user.coins += 500
    snow_added = await award_snowflakes(db, user, 50, apply_blizzard=False)
    progress.winter_boxes = (progress.winter_boxes or 0) + 1
    await db.commit()

    await callback.answer("Quest reward claimed! +50 ❄️, +500 🪙, +1 🎁 Box!", show_alert=True)
    await cmd_winter_quests(callback, db)


# ----------------------------------------------------
# 3. SNOWBALL FIGHT (/snowball)
# ----------------------------------------------------
@router.callback_query(F.data == "winter_snowball")
@router.message(Command("snowball"))
async def cmd_snowball(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    now = get_ist_now()
    today_str = now.strftime("%Y-%m-%d")
    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)

    if progress.last_snowball_date != today_str:
        progress.snowball_count = 0
        progress.last_snowball_date = today_str

    daily_limit = 8 if is_premium_user(user) else SNOWBALL_DAILY_LIMIT
    if progress.snowball_count >= daily_limit:
        msg = (
            "☃️ <b>Snowball Limit Reached!</b>\n\n"
            + format_blockquote(f"You've thrown all <b>{daily_limit}/{daily_limit}</b> snowballs today! Come back tomorrow.")
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
        await _reply_or_edit(event, msg, builder.as_markup())
        return

    target_user = None
    if isinstance(event, Message) and event.reply_to_message and event.reply_to_message.from_user:
        rep = event.reply_to_message.from_user
        if not rep.is_bot and rep.id != user.user_id:
            target_user = await get_or_create_user(db, rep.id, rep.username, rep.first_name)

    target_name = escape_html(target_user.first_name or target_user.username or "Player") if target_user else "Frosty the Snowman"
    sender_name = escape_html(user.first_name or user.username or "You")

    roll = random.random()
    progress.snowball_count += 1

    if roll < 0.15:
        snow_gain = await award_snowflakes(db, user, 50)
        gold_gain = 250
        user.coins += gold_gain
        outcome = (
            f"💥 <b>CRITICAL ICE-BALL!</b>\n"
            f"<b>{sender_name}</b> froze <b>{target_name}</b> solid!\n\n"
            f"❄️ <b>+{snow_gain} Snowflakes</b>  |  🪙 <b>+{gold_gain} {config.CURRENCY_NAME}</b>"
        )
    elif roll < 0.65:
        base_snow = random.randint(20, 35)
        snow_gain = await award_snowflakes(db, user, base_snow)
        gold_gain = 100
        user.coins += gold_gain
        outcome = (
            f"🎯 <b>DIRECT HIT!</b>\n"
            f"<b>{sender_name}</b> nailed <b>{target_name}</b> right in the face!\n\n"
            f"❄️ <b>+{snow_gain} Snowflakes</b>  |  🪙 <b>+{gold_gain} {config.CURRENCY_NAME}</b>"
        )
    else:
        if target_user:
            target_snow = await award_snowflakes(db, target_user, 10)
            outcome = (
                f"💨 <b>DODGED!</b>\n"
                f"<b>{target_name}</b> sidestepped <b>{sender_name}</b>'s snowball and counter-scooped <b>+{target_snow} ❄️</b>!"
            )
        else:
            snow_gain = await award_snowflakes(db, user, 5)
            outcome = (
                f"💨 <b>WHOOSH!</b>\n"
                f"<b>{target_name}</b> ducked! You still salvaged <b>+{snow_gain} ❄️ Snowflakes</b>."
            )

    await db.commit()
    remaining = daily_limit - progress.snowball_count
    text = (
        "☃️ <b>SNOWBALL FIGHT!</b>\n\n"
        + format_blockquote(f"{outcome}\n\n🎯 <b>Throws left today:</b> {remaining}/{daily_limit}")
    )
    builder = InlineKeyboardBuilder()
    if remaining > 0:
        builder.row(InlineKeyboardButton(text="☃️ Throw Again", callback_data="winter_snowball"))
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await _reply_or_edit(event, text, builder.as_markup())


# ----------------------------------------------------
# 4. MULTI-TIER COMMUNITY WORLD BOSS (/boss & /attack)
# ----------------------------------------------------
def _hp_bar(current: int, maximum: int, length: int = 12) -> str:
    ratio = max(0.0, min(1.0, current / maximum)) if maximum else 0.0
    filled = int(round(ratio * length))
    return "█" * filled + "░" * (length - filled)


async def _distribute_boss_rewards(db: AsyncSession, boss: WinterBoss):
    if boss.rewards_distributed:
        return
    boss.rewards_distributed = True
    stmt = (
        select(WinterEventProgress)
        .where(WinterEventProgress.boss_damage > 0)
        .order_by(desc(WinterEventProgress.boss_damage))
    )
    res = await db.execute(stmt)
    participants = res.scalars().all()

    for idx, prog in enumerate(participants):
        u_res = await db.execute(select(User).where(User.user_id == prog.user_id))
        u = u_res.scalar_one_or_none()
        if not u:
            continue
        u.coins += 500
        await award_snowflakes(db, u, 50, apply_blizzard=False)
        if idx < 3:
            prog.winter_boxes = (prog.winter_boxes or 0) + 1
            char = await get_random_character_by_rarity(db, config.WINTER_RARITY_NAME)
            if char:
                db.add(UserCharacter(user_id=u.user_id, character_id=char.id, nickname=char.name))


@router.callback_query(F.data == "winter_boss")
@router.message(Command("boss"))
async def cmd_boss(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    boss = await get_or_create_winter_boss(db)
    await db.commit()

    boss_lvl = boss.level or 1
    is_final = boss_lvl >= FINAL_BOSS_LEVEL
    bar = _hp_bar(boss.current_hp, boss.max_hp)
    status = (
        ("👑 <b>FINAL BOSS DEFEATED!</b> Re-challenge the Final Boss below!" if is_final else "💀 <b>DEFEATED!</b> Summon the next tier below!")
        if boss.defeated
        else f"❤️ <b>HP:</b> [{bar}] {boss.current_hp:,} / {boss.max_hp:,}"
    )

    builder = InlineKeyboardBuilder()
    if boss.defeated:
        if is_final:
            builder.row(InlineKeyboardButton(text=f"🔥 Re-summon Final Boss (Lv.{FINAL_BOSS_LEVEL})", callback_data="winter_boss_next"))
        else:
            next_lvl = boss_lvl + 1
            btn_label = f"🔥 Summon FINAL BOSS (Lv.{next_lvl})" if next_lvl == FINAL_BOSS_LEVEL else f"🐉 Summon Lv.{next_lvl} Boss"
            builder.row(InlineKeyboardButton(text=btn_label, callback_data="winter_boss_next"))
    else:
        builder.row(
            InlineKeyboardButton(text="⚔️ Attack Boss (Free)", callback_data="winter_boss_attack"),
            InlineKeyboardButton(text="❄️ Power Strike (10 ❄️)", callback_data="winter_boss_boost"),
        )
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))

    title_prefix = "🔥 <b>FINAL BOSS" if is_final else "🐉 <b>World Boss"
    text = (
        f"{title_prefix} (Lv.{boss_lvl}): {escape_html(boss.name)}</b>\n\n"
        + format_blockquote(
            f"{status}\n\n"
            f"⚔️ <b>Your Total Raid Damage:</b> {progress.boss_damage:,}\n"
            f"💡 <i>Tip: Equip a Winter-rarity favorite character for +50 bonus damage!</i>\n\n"
            "🏆 <b>Victory Rewards:</b>\n"
            "• All Raiders: +500 🪙 &amp; +50 ❄️\n"
            "• Top 3 Damage: +1× Winter Character &amp; +1× 🎁 Box"
        )
    )
    await _reply_or_edit(event, text, builder.as_markup())


@router.callback_query(F.data == "winter_boss_next")
async def cb_boss_next(callback: CallbackQuery, db: AsyncSession):
    if not is_winter_event_active(user_id=callback.from_user.id):
        await callback.answer("Winter Event is not active!", show_alert=True)
        return
    boss = await get_or_create_winter_boss(db)
    if boss.defeated:
        next_lvl = FINAL_BOSS_LEVEL if (boss.level or 1) >= FINAL_BOSS_LEVEL else (boss.level or 1) + 1
        await spawn_next_winter_boss(db, next_lvl)
        await db.commit()
        msg = "🔥 The FINAL BOSS has appeared!" if next_lvl == FINAL_BOSS_LEVEL else "A stronger Frost Boss has appeared!"
        await callback.answer(msg, show_alert=False)
    await cmd_boss(callback, db)


async def _perform_boss_attack(event, db: AsyncSession, spend_snow: bool = False):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    boss = await get_or_create_winter_boss(db)
    if boss.defeated:
        next_lvl = FINAL_BOSS_LEVEL if (boss.level or 1) >= FINAL_BOSS_LEVEL else (boss.level or 1) + 1
        boss = await spawn_next_winter_boss(db, next_lvl)

    is_vip = is_premium_user(user)
    cooldown_secs = (BOSS_COOLDOWN_SECONDS // 2) if is_vip else BOSS_COOLDOWN_SECONDS
    now_ts = int(time.time())
    if spend_snow:
        if (user.snowflakes or 0) < 10:
            if isinstance(event, CallbackQuery):
                await event.answer("You need 10 ❄️ Snowflakes for a Power Strike!", show_alert=True)
            else:
                await event.reply("❌ You need 10 ❄️ Snowflakes for a Power Strike!")
            return
        user.snowflakes -= 10
    else:
        elapsed = now_ts - (progress.last_boss_attack_at or 0)
        if elapsed < cooldown_secs:
            rem = cooldown_secs - elapsed
            mins = max(1, rem // 60)
            if isinstance(event, CallbackQuery):
                await event.answer(f"Cooldown! Wait {mins}m or use Power Strike (10 ❄️).", show_alert=True)
            else:
                await event.reply(f"⏳ Attack on cooldown! Wait <b>{mins}m</b> or tap Power Strike (10 ❄️).", parse_mode="HTML")
            return
        progress.last_boss_attack_at = now_ts

    dmg = random.randint(85, 185)
    fav_bonus = 0
    if user.favorite_character_id:
        c_res = await db.execute(select(Character).where(Character.id == user.favorite_character_id))
        fav_char = c_res.scalar_one_or_none()
        if fav_char and fav_char.rarity.lower() == config.WINTER_RARITY_NAME.lower():
            fav_bonus = 50
            dmg += fav_bonus

    if spend_snow:
        dmg += 60
    if is_vip:
        dmg += 40

    boss.current_hp = max(0, boss.current_hp - dmg)
    progress.boss_damage = (progress.boss_damage or 0) + dmg
    sync_daily_quest_date(progress)
    progress.daily_boss_hits = (progress.daily_boss_hits or 0) + 1
    snow_gain = await award_snowflakes(db, user, 1, apply_blizzard=False, apply_vip=False)

    defeated_now = False
    if boss.current_hp == 0 and not boss.defeated:
        boss.defeated = True
        boss.defeated_at = datetime.datetime.utcnow()
        await _distribute_boss_rewards(db, boss)
        defeated_now = True

    await db.commit()

    boss_lvl = boss.level or 1
    is_final = boss_lvl >= FINAL_BOSS_LEVEL
    bar = _hp_bar(boss.current_hp, boss.max_hp)
    extra = f"\n❄️ <i>Winter Favorite Bonus: +{fav_bonus} DMG</i>" if fav_bonus else ""
    victory = f"\n\n🎉 <b>{escape_html(boss.name)} HAS FALLEN!</b> Victory rewards sent to all raiders!" if defeated_now else ""

    text = (
        f"⚔️ <b>Boss Strike — {escape_html(boss.name)} (Lv.{boss_lvl})</b>\n\n"
        + format_blockquote(
            f"💥 <b>Damage Dealt:</b> {dmg} DMG{extra}\n"
            f"❄️ <b>Earned:</b> +{snow_gain} Snowflake\n"
            f"❤️ <b>Boss HP:</b> [{bar}] {boss.current_hp:,} / {boss.max_hp:,}"
            f"{victory}"
        )
    )
    builder = InlineKeyboardBuilder()
    if boss.defeated:
        if is_final:
            builder.row(InlineKeyboardButton(text=f"🔥 Re-summon Final Boss (Lv.{FINAL_BOSS_LEVEL})", callback_data="winter_boss_next"))
        else:
            next_lvl = boss_lvl + 1
            btn_label = f"🔥 Summon FINAL BOSS (Lv.{next_lvl})" if next_lvl == FINAL_BOSS_LEVEL else f"🐉 Summon Lv.{next_lvl} Boss"
            builder.row(InlineKeyboardButton(text=btn_label, callback_data="winter_boss_next"))
    else:
        builder.row(InlineKeyboardButton(text="❄️ Power Strike (10 ❄️)", callback_data="winter_boss_boost"))
    builder.row(InlineKeyboardButton(text="🔙 Boss Status", callback_data="winter_boss"))
    await _reply_or_edit(event, text, builder.as_markup())


@router.message(Command("attack"))
async def cmd_attack(message: Message, db: AsyncSession):
    await _perform_boss_attack(message, db, spend_snow=False)


@router.callback_query(F.data == "winter_boss_attack")
async def cb_boss_attack(callback: CallbackQuery, db: AsyncSession):
    await _perform_boss_attack(callback, db, spend_snow=False)


@router.callback_query(F.data == "winter_boss_boost")
async def cb_boss_boost(callback: CallbackQuery, db: AsyncSession):
    await _perform_boss_attack(callback, db, spend_snow=True)


# ----------------------------------------------------
# 5. SECRET SANTA GIFT EXCHANGE (/santa)
# ----------------------------------------------------
@router.callback_query(F.data == "winter_santa")
async def cb_santa_info(callback: CallbackQuery, db: AsyncSession):
    text = (
        "🎅 <b>Secret Santa Gift Exchange</b>\n\n"
        + format_blockquote(
            f"Spread holiday cheer! Use any of these:\n"
            f"• Reply to a player with <code>/santa</code>\n"
            f"• <code>/santa @username</code> or <code>/santa user_id</code>\n"
            f"• <code>/santa random</code> (gift a random player!)\n\n"
            f"💰 <b>Cost:</b> {SANTA_GOLD_COST} {config.CURRENCY_EMOJI} {config.CURRENCY_NAME} (max {SANTA_DAILY_LIMIT}/day)\n"
            f"🎁 <b>Recipient Gets:</b> 300–600 Gold, 25–45 ❄️, or a Rare+ Character!\n"
            f"✨ <b>Sender Bonus:</b> +15 ❄️ Snowflakes"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await _reply_or_edit(callback, text, builder.as_markup())


async def _resolve_santa_recipient(message: Message, db: AsyncSession, sender_id: int) -> Optional[User]:
    if message.reply_to_message and message.reply_to_message.from_user:
        rep = message.reply_to_message.from_user
        if rep.is_bot or rep.id == sender_id:
            return None
        return await get_or_create_user(db, rep.id, rep.username, rep.first_name)

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return None
    arg = parts[1].strip()

    if arg.lower() == "random":
        res = await db.execute(select(User).where(User.user_id != sender_id).order_by(func.random()).limit(1))
        return res.scalar_one_or_none()
    if arg.isdigit():
        uid = int(arg)
        if uid == sender_id:
            return None
        res = await db.execute(select(User).where(User.user_id == uid))
        return res.scalar_one_or_none()

    uname = arg.lstrip("@")
    res = await db.execute(select(User).where(User.username.ilike(uname), User.user_id != sender_id))
    return res.scalar_one_or_none()


@router.message(Command("santa"))
async def cmd_santa(message: Message, db: AsyncSession):
    if not is_winter_event_active(user_id=message.from_user.id):
        await message.reply(_event_inactive_text(), parse_mode="HTML")
        return

    sender = await get_or_create_user(db, message.from_user.id, message.from_user.username, message.from_user.first_name)
    recipient = await _resolve_santa_recipient(message, db, sender.user_id)
    if not recipient:
        await message.reply(
            "🎅 <b>Secret Santa</b>\n\n"
            + format_blockquote(
                f"Reply to a player with <code>/santa</code>, use <code>/santa @username</code>, or <code>/santa random</code>!\n"
                f"Cost: <b>{SANTA_GOLD_COST} {config.CURRENCY_EMOJI}</b>"
            ),
            parse_mode="HTML",
        )
        return

    now = get_ist_now()
    today_str = now.strftime("%Y-%m-%d")
    progress = await get_or_create_winter_progress(db, sender.user_id)

    if progress.last_santa_date != today_str:
        progress.santa_count = 0
        progress.last_santa_date = today_str

    if progress.santa_count >= SANTA_DAILY_LIMIT:
        await message.reply(f"🎅 You've already sent <b>{SANTA_DAILY_LIMIT}/{SANTA_DAILY_LIMIT}</b> Secret Santa gifts today!", parse_mode="HTML")
        return

    if sender.coins < SANTA_GOLD_COST:
        await message.reply(f"❌ You need <b>{SANTA_GOLD_COST} {config.CURRENCY_EMOJI}</b> to wrap a Secret Santa gift!", parse_mode="HTML")
        return

    sender.coins -= SANTA_GOLD_COST
    progress.santa_count += 1
    sender_snow = await award_snowflakes(db, sender, 15)

    roll = random.random()
    if roll < 0.25:
        char = await roll_winter_box_character(db, frost_box=False)
        if char:
            db.add(UserCharacter(user_id=recipient.user_id, character_id=char.id, nickname=char.name))
            gift_text = f"{get_rarity_emoji(char.rarity)} <b>{escape_html(char.name)}</b> ({char.rarity})"
        else:
            recipient.coins += 450
            gift_text = f"450 {config.CURRENCY_EMOJI} {config.CURRENCY_NAME}"
    elif roll < 0.65:
        rec_snow = await award_snowflakes(db, recipient, random.randint(25, 45))
        gift_text = f"{rec_snow} ❄️ Snowflakes"
    else:
        rec_gold = random.randint(300, 600)
        recipient.coins += rec_gold
        gift_text = f"{rec_gold} {config.CURRENCY_EMOJI} {config.CURRENCY_NAME}"

    await db.commit()

    s_name = escape_html(sender.first_name or sender.username or "Santa")
    r_name = escape_html(recipient.first_name or recipient.username or "Friend")
    await message.reply(
        f"🎅 <b>Secret Santa Delivery!</b> 🎁\n\n"
        + format_blockquote(
            f"<b>{s_name}</b> sent a wrapped gift to <b>{r_name}</b>!\n\n"
            f"🎁 <b>Inside the Gift:</b> {gift_text}\n"
            f"✨ <b>Sender Bonus:</b> +{sender_snow} ❄️ Snowflakes"
        ),
        parse_mode="HTML",
    )


# ----------------------------------------------------
# 6. WINTER MYSTERY BOXES & WINTER SHOP (/winterbox, /wintershop)
# ----------------------------------------------------
async def _open_mystery_box(event, db: AsyncSession, frost_box: bool = False, from_inventory: bool = True):
    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)

    if from_inventory:
        if (progress.winter_boxes or 0) <= 0:
            msg = "🎁 You don't have any Winter Mystery Boxes! Get them from <code>/advent</code>, <code>/winterquests</code>, or <code>/wintershop</code>."
            await _reply_or_edit(event, msg)
            return
        progress.winter_boxes -= 1

    char = await roll_winter_box_character(db, frost_box=frost_box)
    if not char:
        await _reply_or_edit(event, "❌ No characters found in the database yet.")
        return

    db.add(UserCharacter(user_id=user.user_id, character_id=char.id, nickname=char.name))
    await db.commit()

    box_title = "🧊 Frost Mythical Box Opened!" if frost_box else "🎁 Winter Mystery Box Opened!"
    r_emoji = get_rarity_emoji(char.rarity)
    text = (
        f"<b>{box_title}</b>\n\n"
        + format_blockquote(
            f"✨ <b>You pulled:</b> {escape_html(char.name)}\n"
            f"🎦 <b>Anime:</b> {escape_html(char.anime)}\n"
            f"{r_emoji} <b>Rarity:</b> {char.rarity}\n\n"
            f"🎒 <b>Remaining Boxes:</b> {progress.winter_boxes or 0}"
        )
    )
    builder = InlineKeyboardBuilder()
    if (progress.winter_boxes or 0) > 0:
        builder.row(InlineKeyboardButton(text=f"🎁 Open Another ({progress.winter_boxes})", callback_data="winter_open_box"))
    builder.row(
        InlineKeyboardButton(text="🛍️ Winter Shop", callback_data="winter_shop"),
        InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"),
    )
    await _send_character_pull(event, char, text, builder.as_markup())


@router.callback_query(F.data == "winter_open_box")
@router.message(Command("winterbox"))
async def cmd_winterbox(event, db: AsyncSession):
    await _open_mystery_box(event, db, frost_box=False, from_inventory=True)


@router.callback_query(F.data == "winter_shop")
@router.message(Command("wintershop"))
async def cmd_wintershop(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    is_vip = is_premium_user(user)
    vip_header = "👑 <b>VIP Discount Active:</b> 20% OFF all items!\n" if is_vip else ""
    lines = [
        f"{vip_header}❄️ <b>Your Snowflakes:</b> {(user.snowflakes or 0):,}\n"
        f"{config.CURRENCY_EMOJI} <b>Your {config.CURRENCY_NAME}:</b> {(user.coins or 0):,}\n"
    ]
    builder = InlineKeyboardBuilder()

    for key, item in WINTER_SHOP_ITEMS.items():
        cost = int(round(item["cost"] * 0.8)) if is_vip else item["cost"]
        currency = item.get("currency", "snowflakes")
        price_str = f"{cost:,} {config.CURRENCY_EMOJI}" if currency == "coins" else f"{cost:,} ❄️"
        lines.append(f"{item['emoji']} <b>{item['name']}</b> — <b>{price_str}</b>\n<i>{item['desc']}</i>")
        builder.row(InlineKeyboardButton(text=f"{item['emoji']} {item['name']} ({price_str})", callback_data=f"winter_buy_{key}"))

    builder.row(
        InlineKeyboardButton(text="🎨 Profile Themes (/shop)", callback_data="dm_shop"),
        InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"),
    )

    text = "🛍️ <b>Winter Frostfall Shop (Dec 1 – 25)</b>\n\n" + format_blockquote("\n\n".join(lines))
    await _reply_or_edit(event, text, builder.as_markup())


@router.callback_query(F.data.startswith("winter_buy_"))
async def cb_winter_buy(callback: CallbackQuery, db: AsyncSession):
    if not is_winter_event_active(user_id=callback.from_user.id):
        await callback.answer("Winter Event is not active!", show_alert=True)
        return

    item_key = callback.data.replace("winter_buy_", "")
    item = WINTER_SHOP_ITEMS.get(item_key)
    if not item:
        await callback.answer("Invalid item!", show_alert=True)
        return

    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    is_vip = is_premium_user(user)
    cost = int(round(item["cost"] * 0.8)) if is_vip else item["cost"]
    currency = item.get("currency", "snowflakes")

    if currency == "coins":
        if (user.coins or 0) < cost:
            await callback.answer(f"Need {cost:,} {config.CURRENCY_NAME}! You have {(user.coins or 0):,}.", show_alert=True)
            return
        user.coins -= cost
    else:
        if (user.snowflakes or 0) < cost:
            await callback.answer(f"Need {cost:,} ❄️ Snowflakes! You have {(user.snowflakes or 0):,} ❄️.", show_alert=True)
            return
        user.snowflakes -= cost

    if item_key in ("box_normal", "box_frost"):
        await db.commit()
        await _open_mystery_box(callback, db, frost_box=(item_key == "box_frost"), from_inventory=False)
        return

    if "tag" in item:
        user.premium_tag = item["tag"]
        await db.commit()
        await callback.answer(f"Equipped {item['tag']}!", show_alert=True)
    elif item_key == "gold_pouch":
        user.coins += 150
        await db.commit()
        await callback.answer("+150 Gold added!", show_alert=True)

    await cmd_wintershop(callback, db)


# ----------------------------------------------------
# 7. WINTER LEADERBOARDS (/wintertop)
# ----------------------------------------------------
@router.callback_query(F.data.startswith("winter_top_"))
@router.message(Command("wintertop"))
async def cmd_wintertop(event, db: AsyncSession):
    tab = "snowflakes"
    if isinstance(event, CallbackQuery):
        tab = event.data.replace("winter_top_", "")

    if tab == "catches":
        title = "☃️ Top Winter Catchers"
        stmt = select(User).where(User.winter_catches > 0).order_by(desc(User.winter_catches)).limit(10)
        res = await db.execute(stmt)
        rows = [(escape_html(u.first_name or u.username or str(u.user_id)), f"{u.winter_catches:,} catches") for u in res.scalars().all()]
    elif tab == "boss":
        title = "🐉 Top Frost Boss Raiders"
        stmt = (
            select(WinterEventProgress, User)
            .join(User, User.user_id == WinterEventProgress.user_id)
            .where(WinterEventProgress.boss_damage > 0)
            .order_by(desc(WinterEventProgress.boss_damage))
            .limit(10)
        )
        res = await db.execute(stmt)
        rows = [
            (escape_html(u.first_name or u.username or str(u.user_id)), f"{p.boss_damage:,} DMG")
            for p, u in res.all()
        ]
    else:
        title = "❄️ Top Snowflake Collectors"
        stmt = (
            select(WinterEventProgress, User)
            .join(User, User.user_id == WinterEventProgress.user_id)
            .where(WinterEventProgress.snowflakes_earned > 0)
            .order_by(desc(WinterEventProgress.snowflakes_earned))
            .limit(10)
        )
        res = await db.execute(stmt)
        rows = [
            (escape_html(u.first_name or u.username or str(u.user_id)), f"{p.snowflakes_earned:,} ❄️")
            for p, u in res.all()
        ]

    medals = ["🥇", "🥈", "🥉"]
    if rows:
        board = "\n".join(
            f"{medals[i] if i < 3 else f'<b>#{i+1}</b>'} {name} — <b>{val}</b>"
            for i, (name, val) in enumerate(rows)
        )
    else:
        board = "<i>No Winter Event records yet. Be the first!</i>"

    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="❄️ Snowflakes", callback_data="winter_top_snowflakes"),
        InlineKeyboardButton(text="☃️ Catches", callback_data="winter_top_catches"),
        InlineKeyboardButton(text="🐉 Boss", callback_data="winter_top_boss"),
    )
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))

    text = f"🏆 <b>{title}</b>\n\n" + format_blockquote(board)
    await _reply_or_edit(event, text, builder.as_markup())


# ----------------------------------------------------
# 8. ADMIN EVENT ON/OFF TOGGLE (/toggleevent)
# ----------------------------------------------------
async def _is_bot_admin(db: AsyncSession, user_id: int) -> bool:
    if user_id in getattr(config, "ADMIN_IDS", []):
        return True
    res = await db.execute(select(BotAdmin).where(BotAdmin.user_id == user_id))
    return res.scalar_one_or_none() is not None


@router.callback_query(F.data.startswith("winter_toggle_"))
@router.message(Command("toggleevent", "wintertoggle"))
async def cmd_toggleevent(event, db: AsyncSession):
    if not await _is_bot_admin(db, event.from_user.id):
        if isinstance(event, CallbackQuery):
            await event.answer("❌ Admin only command!", show_alert=True)
        else:
            await event.reply("❌ Only bot admins can toggle the Winter Event.")
        return

    current = get_winter_event_enabled()
    if isinstance(event, CallbackQuery):
        new_state = event.data.endswith("_on")
    else:
        parts = (event.text or "").split(maxsplit=1)
        arg = parts[1].strip().lower() if len(parts) > 1 else ""
        if arg in ("on", "enable", "true", "1"):
            new_state = True
        elif arg in ("off", "disable", "false", "0"):
            new_state = False
        else:
            new_state = not current

    set_winter_event_enabled(new_state)
    active_now = is_winter_event_active(user_id=event.from_user.id)
    state_label = "🟢 <b>ON (Enabled)</b>" if new_state else "🔴 <b>OFF (Disabled)</b>"
    date_note = (
        "Live right now!"
        if active_now
        else ("Armed and will run automatically Dec 1 – Dec 25." if new_state else "All Winter Event commands &amp; drops are paused.")
    )

    builder = InlineKeyboardBuilder()
    if new_state:
        builder.row(InlineKeyboardButton(text="🔴 Turn Event OFF", callback_data="winter_toggle_off"))
    else:
        builder.row(InlineKeyboardButton(text="🟢 Turn Event ON", callback_data="winter_toggle_on"))

    text = (
        "⚙️ <b>Winter Event Toggle</b>\n\n"
        + format_blockquote(f"<b>Status:</b> {state_label}\nℹ️ {date_note}")
    )
    await _reply_or_edit(event, text, builder.as_markup())


# ----------------------------------------------------
# 9. VIP DAILY WINTER GIFT (/vipwinter)
# ----------------------------------------------------
@router.callback_query(F.data == "winter_vip_gift")
@router.message(Command("vipwinter"))
async def cmd_vip_winter(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    if not is_premium_user(user):
        msg = (
            "👑 <b>VIP Daily Winter Gift</b>\n\n"
            + format_blockquote(
                "This exclusive daily reward is for <b>VIP / Premium</b> trainers!\n"
                "Check <code>/vipplan</code> to unlock 1.5× ❄️ drops, 20% off Winter Shop, 8 snowballs/day, and daily VIP gifts!"
            )
        )
        await _reply_or_edit(event, msg)
        return

    now = get_ist_now()
    today_str = now.strftime("%Y-%m-%d")
    progress = await get_or_create_winter_progress(db, user.user_id)
    if progress.last_vip_winter_date == today_str:
        msg = (
            "👑 <b>VIP Daily Winter Gift</b>\n\n"
            + format_blockquote("✅ You've already claimed today's VIP Winter Gift! Come back tomorrow.")
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
        await _reply_or_edit(event, msg, builder.as_markup())
        return

    progress.last_vip_winter_date = today_str
    user.coins += 500
    snow_added = await award_snowflakes(db, user, 75, apply_blizzard=False, apply_vip=False)
    got_box = random.random() < 0.35
    if got_box:
        progress.winter_boxes = (progress.winter_boxes or 0) + 1
    await db.commit()

    box_line = "\n🎁 <b>Bonus Luck:</b> +1× Winter Mystery Box!" if got_box else ""
    text = (
        "👑 <b>VIP Daily Winter Gift Claimed!</b>\n\n"
        + format_blockquote(
            f"❄️ <b>+{snow_added} Snowflakes</b>\n"
            f"🪙 <b>+500 {config.CURRENCY_NAME}</b>"
            f"{box_line}"
        )
    )
    builder = InlineKeyboardBuilder()
    if (progress.winter_boxes or 0) > 0:
        builder.row(InlineKeyboardButton(text=f"🎁 Open Mystery Box ({progress.winter_boxes})", callback_data="winter_open_box"))
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await _reply_or_edit(event, text, builder.as_markup())


# ----------------------------------------------------
# 10. DAILY WINTER CHARACTER CLAIM (/winterclaim)
# ----------------------------------------------------
@router.callback_query(F.data == "winter_claim")
@router.message(Command("winterclaim"))
async def cmd_winter_claim(event, db: AsyncSession):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)

    now = get_ist_now()
    today_reset = now.replace(hour=5, minute=30, second=0, microsecond=0)
    if now < today_reset:
        last_reset = today_reset - datetime.timedelta(days=1)
        next_reset = today_reset
    else:
        last_reset = today_reset
        next_reset = today_reset + datetime.timedelta(days=1)

    last_ts = progress.last_winter_claim_at or 0
    last_dt = datetime.datetime.fromtimestamp(last_ts, tz=now.tzinfo)
    if last_dt >= last_reset:
        rem = int((next_reset - now).total_seconds())
        hrs = rem // 3600
        mins = (rem % 3600) // 60
        msg = (
            "❄️ <b>Winter Claim Cooldown</b>\n\n"
            + format_blockquote(f"You already claimed your daily <b>Winter</b> character!\nCome back in <b>{hrs}h {mins}m</b>.")
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
        await _reply_or_edit(event, msg, builder.as_markup())
        return

    char = await get_random_character_by_rarity(db, config.WINTER_RARITY_NAME)
    if not char:
        await _reply_or_edit(event, "❌ No <b>Winter</b> rarity characters found in the database yet.")
        return

    progress.last_winter_claim_at = int(time.time())
    user.winter_catches = (user.winter_catches or 0) + 1
    db.add(UserCharacter(user_id=user.user_id, character_id=char.id, nickname=char.name))
    snow_added = await award_snowflakes(db, user, 15)
    await db.commit()

    r_emoji = get_rarity_emoji(char.rarity)
    text = (
        "❄️ <b>Daily Winter Claim!</b> 🎄\n\n"
        + format_blockquote(
            f"✨ <b>Character:</b> {escape_html(char.name)}\n"
            f"🎦 <b>Anime:</b> {escape_html(char.anime)}\n"
            f"{r_emoji} <b>Rarity:</b> {char.rarity}\n"
            f"❄️ <b>Bonus:</b> +{snow_added} Snowflakes"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await _send_character_pull(event, char, text, builder.as_markup())
