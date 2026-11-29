import datetime
import random
import time
from typing import Optional

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

import config
from database.models import BotAdmin, Character, User, UserCharacter, WinterBoss, WinterEventProgress
from handlers.start import get_or_create_user
from utils.emojis import get_emoji
from utils.formatters import escape_html, format_blockquote, get_rarity_emoji
from utils.settings import get_winter_event_enabled, set_winter_event_enabled
from utils.winter import (
    award_snowflakes,
    get_event_day,
    get_ist_now,
    get_or_create_winter_boss,
    get_or_create_winter_progress,
    get_random_character_by_rarity,
    is_blizzard_active,
    is_winter_event_active,
    roll_winter_box_character,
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
        "cost": 75,
        "desc": "Rolls Rare / Epic / Legendary / Winter character",
    },
    "box_frost": {
        "name": "Frost Mythical Box",
        "emoji": "🧊",
        "cost": 250,
        "desc": "High Winter (50%) & Mythical (15%) chance!",
    },
    "tag_frostborn": {
        "name": "Tag: ❄️ Frostborn",
        "emoji": "🏷️",
        "cost": 180,
        "tag": "❄️ Frostborn",
        "desc": "Equips the limited ❄️ Frostborn profile tag",
    },
    "tag_santa": {
        "name": "Tag: 🎅 Santa's Ace",
        "emoji": "🏷️",
        "cost": 220,
        "tag": "🎅 Santa's Ace",
        "desc": "Equips the limited 🎅 Santa's Ace profile tag",
    },
    "tag_sovereign": {
        "name": "Tag: 👑 Winter Sovereign",
        "emoji": "🏷️",
        "cost": 300,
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
    if isinstance(event, CallbackQuery):
        try:
            await event.message.edit_text(text, parse_mode="HTML", reply_markup=reply_markup)
        except Exception:
            await event.message.answer(text, parse_mode="HTML", reply_markup=reply_markup)
        await event.answer()
    else:
        await event.answer(text, parse_mode="HTML", reply_markup=reply_markup)


def _hub_keyboard(boxes: int = 0):
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📅 Advent Calendar", callback_data="winter_advent"),
        InlineKeyboardButton(text="🛍️ Winter Shop", callback_data="winter_shop"),
    )
    builder.row(
        InlineKeyboardButton(text="☃️ Snowball Fight", callback_data="winter_snowball"),
        InlineKeyboardButton(text="🐉 Frost Boss", callback_data="winter_boss"),
    )
    builder.row(
        InlineKeyboardButton(text="🎅 Secret Santa", callback_data="winter_santa"),
        InlineKeyboardButton(text="🏆 Leaderboard", callback_data="winter_top_snowflakes"),
    )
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

    text = (
        "❄️ <b>AniVerse Frostfall Festival (Dec 1 – 25)</b> 🎄\n\n"
        + format_blockquote(
            f"{status_line}\n"
            f"{weather_line}\n\n"
            f"❄️ <b>Your Snowflakes:</b> {(user.snowflakes or 0):,}\n"
            f"🎁 <b>Mystery Boxes:</b> {progress.winter_boxes or 0}\n"
            f"☃️ <b>Winter Catches:</b> {user.winter_catches or 0}\n\n"
            "<b>Commands:</b>\n"
            "• <code>/advent</code> — Daily 25-day gift calendar\n"
            "• <code>/snowball</code> — Throw snowballs (5/day)\n"
            "• <code>/boss</code> &amp; <code>/attack</code> — Raid The Frost King\n"
            "• <code>/santa</code> — Send Secret Santa gifts\n"
            "• <code>/wintershop</code> — Spend Snowflakes\n"
            "• <code>/wintertop</code> — Event Leaderboards"
        )
    )
    await _reply_or_edit(event, text, _hub_keyboard(progress.winter_boxes or 0))


# ----------------------------------------------------
# 1. 25-DAY ADVENT CALENDAR (/advent)
# ----------------------------------------------------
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

    status_msg = (
        f"{get_emoji('success')} <b>Already claimed today!</b> Come back tomorrow."
        if already_claimed
        else "✨ <b>Ready to claim!</b> Tap the button below."
    )

    text = (
        f"📅 <b>25-Day Advent Calendar — Day {day}/25</b>\n\n"
        + format_blockquote(
            f"🎄 <b>{spec['label']}</b>\n"
            f"🎁 <b>Today's Reward:</b> {reward_preview}\n\n"
            f"📦 <b>Days Claimed:</b> {len(claimed_days)}/25\n"
            f"{status_msg}"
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
    user.coins += spec["gold"]
    snow_added = await award_snowflakes(db, user, spec["snowflakes"], apply_blizzard=False)
    progress.winter_boxes = (progress.winter_boxes or 0) + spec["boxes"]
    progress.last_advent_date = today_str
    claimed_days.append(str(day))
    progress.advent_days = ",".join(claimed_days)

    bonus_lines = []
    if spec["boxes"]:
        bonus_lines.append(f"🎁 <b>+{spec['boxes']}× Winter Mystery Box</b>")
    if spec["rarity"]:
        char = await get_random_character_by_rarity(db, spec["rarity"])
        if not char:
            char = await roll_winter_box_character(db, frost_box=True)
        if char:
            db.add(UserCharacter(user_id=user.user_id, character_id=char.id, nickname=char.name))
            bonus_lines.append(f"{get_rarity_emoji(char.rarity)} <b>New Character:</b> {escape_html(char.name)} ({char.rarity})")
    if spec["tag"]:
        user.premium_tag = spec["tag"]
        bonus_lines.append(f"🏷️ <b>Tag Unlocked:</b> {spec['tag']}")

    await db.commit()

    extra = ("\n" + "\n".join(bonus_lines)) if bonus_lines else ""
    text = (
        f"🎄 <b>Advent Day {day} Claimed!</b>\n\n"
        + format_blockquote(
            f"🪙 <b>+{spec['gold']:,} {config.CURRENCY_NAME}</b>\n"
            f"❄️ <b>+{snow_added} Snowflakes</b>"
            f"{extra}\n\n"
            f"📦 <b>Total Claimed:</b> {len(claimed_days)}/25 Days"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
    await callback.answer(f"Day {day} claimed!", show_alert=False)


# ----------------------------------------------------
# 2. SNOWBALL FIGHT (/snowball)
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

    if progress.snowball_count >= SNOWBALL_DAILY_LIMIT:
        msg = (
            "☃️ <b>Snowball Limit Reached!</b>\n\n"
            + format_blockquote(f"You've thrown all <b>{SNOWBALL_DAILY_LIMIT}/{SNOWBALL_DAILY_LIMIT}</b> snowballs today! Come back tomorrow.")
        )
        await _reply_or_edit(event, msg)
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
    remaining = SNOWBALL_DAILY_LIMIT - progress.snowball_count
    text = (
        "☃️ <b>SNOWBALL FIGHT!</b>\n\n"
        + format_blockquote(f"{outcome}\n\n🎯 <b>Throws left today:</b> {remaining}/{SNOWBALL_DAILY_LIMIT}")
    )
    builder = InlineKeyboardBuilder()
    if remaining > 0:
        builder.row(InlineKeyboardButton(text="☃️ Throw Again", callback_data="winter_snowball"))
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await _reply_or_edit(event, text, builder.as_markup())


# ----------------------------------------------------
# 3. COMMUNITY WORLD BOSS (/boss & /attack)
# ----------------------------------------------------
def _hp_bar(current: int, maximum: int, length: int = 12) -> str:
    ratio = max(0.0, min(1.0, current / maximum)) if maximum else 0.0
    filled = int(round(ratio * length))
    return "█" * filled + "░" * (length - filled)


async def _distribute_boss_rewards(db: AsyncSession, boss: WinterBoss):
    if boss.rewards_distributed:
        return
    boss.rewards_distributed = True
    stmt = select(WinterEventProgress).where(WinterEventProgress.boss_damage > 0).order_by(desc(WinterEventProgress.boss_damage))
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

    bar = _hp_bar(boss.current_hp, boss.max_hp)
    status = "💀 <b>DEFEATED!</b> Rewards distributed to all raiders!" if boss.defeated else f"❤️ <b>HP:</b> [{bar}] {boss.current_hp:,} / {boss.max_hp:,}"

    builder = InlineKeyboardBuilder()
    if not boss.defeated:
        builder.row(
            InlineKeyboardButton(text="⚔️ Attack Boss (Free)", callback_data="winter_boss_attack"),
            InlineKeyboardButton(text="❄️ Power Strike (10 ❄️)", callback_data="winter_boss_boost"),
        )
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))

    text = (
        f"🐉 <b>World Boss: {escape_html(boss.name)}</b>\n\n"
        + format_blockquote(
            f"{status}\n\n"
            f"⚔️ <b>Your Total Damage:</b> {progress.boss_damage:,}\n"
            f"💡 <i>Tip: Equip a Winter-rarity favorite character for +50 bonus damage!</i>\n\n"
            "🏆 <b>Victory Rewards:</b>\n"
            "• All Raiders: +500 🪙 &amp; +50 ❄️\n"
            "• Top 3 Damage: +1× Winter Character &amp; +1× 🎁 Box"
        )
    )
    await _reply_or_edit(event, text, builder.as_markup())


async def _perform_boss_attack(event, db: AsyncSession, spend_snow: bool = False):
    if not is_winter_event_active(user_id=event.from_user.id):
        await _reply_or_edit(event, _event_inactive_text())
        return

    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)
    boss = await get_or_create_winter_boss(db)

    if boss.defeated:
        msg = "💀 <b>The Frost King has already been defeated!</b> Check <code>/wintertop</code> for raid standings."
        await _reply_or_edit(event, msg)
        return

    now_ts = int(time.time())
    if spend_snow:
        if (user.snowflakes or 0) < 10:
            if isinstance(event, CallbackQuery):
                await callback_err(event, "You need 10 ❄️ Snowflakes for a Power Strike!")
            else:
                await event.reply("❌ You need 10 ❄️ Snowflakes for a Power Strike!")
            return
        user.snowflakes -= 10
    else:
        elapsed = now_ts - (progress.last_boss_attack_at or 0)
        if elapsed < BOSS_COOLDOWN_SECONDS:
            rem = BOSS_COOLDOWN_SECONDS - elapsed
            mins = rem // 60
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

    boss.current_hp = max(0, boss.current_hp - dmg)
    progress.boss_damage = (progress.boss_damage or 0) + dmg
    snow_gain = await award_snowflakes(db, user, random.randint(10, 20))

    defeated_now = False
    if boss.current_hp == 0 and not boss.defeated:
        boss.defeated = True
        boss.defeated_at = datetime.datetime.utcnow()
        await _distribute_boss_rewards(db, boss)
        defeated_now = True

    await db.commit()

    bar = _hp_bar(boss.current_hp, boss.max_hp)
    extra = f"\n❄️ <i>Winter Favorite Bonus: +{fav_bonus} DMG</i>" if fav_bonus else ""
    victory = "\n\n🎉 <b>THE FROST KING HAS FALLEN!</b> Victory rewards have been sent to all raiders!" if defeated_now else ""

    text = (
        f"⚔️ <b>Boss Strike — {escape_html(boss.name)}</b>\n\n"
        + format_blockquote(
            f"💥 <b>Damage Dealt:</b> {dmg} DMG{extra}\n"
            f"❄️ <b>Earned:</b> +{snow_gain} Snowflakes\n"
            f"❤️ <b>Boss HP:</b> [{bar}] {boss.current_hp:,} / {boss.max_hp:,}"
            f"{victory}"
        )
    )
    builder = InlineKeyboardBuilder()
    if not boss.defeated:
        builder.row(InlineKeyboardButton(text="❄️ Power Strike (10 ❄️)", callback_data="winter_boss_boost"))
    builder.row(InlineKeyboardButton(text="🔙 Boss Status", callback_data="winter_boss"))
    await _reply_or_edit(event, text, builder.as_markup())


async def callback_err(callback: CallbackQuery, msg: str):
    await callback.answer(msg, show_alert=True)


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
# 4. SECRET SANTA GIFT EXCHANGE (/santa)
# ----------------------------------------------------
@router.callback_query(F.data == "winter_santa")
async def cb_santa_info(callback: CallbackQuery, db: AsyncSession):
    text = (
        "🎅 <b>Secret Santa Gift Exchange</b>\n\n"
        + format_blockquote(
            f"Spread holiday cheer! Reply to any player in a group chat with <code>/santa</code> to send a wrapped gift.\n\n"
            f"💰 <b>Cost:</b> {SANTA_GOLD_COST} {config.CURRENCY_EMOJI} {config.CURRENCY_NAME} (max {SANTA_DAILY_LIMIT}/day)\n"
            f"🎁 <b>Recipient Gets:</b> 250–600 Gold, 20–40 ❄️, or a Rare+ Character!\n"
            f"✨ <b>Sender Bonus:</b> +15 ❄️ Snowflakes"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🔙 Winter Hub", callback_data="winter_hub"))
    await _reply_or_edit(callback, text, builder.as_markup())


@router.message(Command("santa"))
async def cmd_santa(message: Message, db: AsyncSession):
    if not is_winter_event_active(user_id=message.from_user.id):
        await message.reply(_event_inactive_text(), parse_mode="HTML")
        return

    if not message.reply_to_message or not message.reply_to_message.from_user:
        await message.reply(
            "🎅 <b>Secret Santa</b>\n\n"
            + format_blockquote(f"Reply to another player's message with <code>/santa</code> to send them a wrapped gift for <b>{SANTA_GOLD_COST} {config.CURRENCY_EMOJI}</b>!"),
            parse_mode="HTML",
        )
        return

    target_tg = message.reply_to_message.from_user
    if target_tg.is_bot or target_tg.id == message.from_user.id:
        await message.reply("❌ You can't send a Secret Santa gift to yourself or a bot!")
        return

    now = get_ist_now()
    today_str = now.strftime("%Y-%m-%d")
    sender = await get_or_create_user(db, message.from_user.id, message.from_user.username, message.from_user.first_name)
    recipient = await get_or_create_user(db, target_tg.id, target_tg.username, target_tg.first_name)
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
# 5. WINTER MYSTERY BOXES & WINTER SHOP (/winterbox, /wintershop)
# ----------------------------------------------------
async def _open_mystery_box(event, db: AsyncSession, frost_box: bool = False, from_inventory: bool = True):
    user = await get_or_create_user(db, event.from_user.id, event.from_user.username, event.from_user.first_name)
    progress = await get_or_create_winter_progress(db, user.user_id)

    if from_inventory:
        if (progress.winter_boxes or 0) <= 0:
            msg = "🎁 You don't have any Winter Mystery Boxes! Get them from <code>/advent</code> or <code>/wintershop</code>."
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
    builder.row(InlineKeyboardButton(text="🛍️ Winter Shop", callback_data="winter_shop"))
    await _reply_or_edit(event, text, builder.as_markup())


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
    lines = [f"❄️ <b>Your Snowflakes:</b> {(user.snowflakes or 0):,}\n"]
    builder = InlineKeyboardBuilder()

    for key, item in WINTER_SHOP_ITEMS.items():
        lines.append(f"{item['emoji']} <b>{item['name']}</b> — <b>{item['cost']} ❄️</b>\n<i>{item['desc']}</i>")
        builder.row(InlineKeyboardButton(text=f"{item['emoji']} {item['name']} ({item['cost']} ❄️)", callback_data=f"winter_buy_{key}"))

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
    if (user.snowflakes or 0) < item["cost"]:
        await callback.answer(f"Need {item['cost']} ❄️ Snowflakes! You have {user.snowflakes or 0} ❄️.", show_alert=True)
        return

    user.snowflakes -= item["cost"]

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
# 6. WINTER LEADERBOARDS (/wintertop)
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
        stmt = select(WinterEventProgress).where(WinterEventProgress.boss_damage > 0).order_by(desc(WinterEventProgress.boss_damage)).limit(10)
        res = await db.execute(stmt)
        rows = []
        for p in res.scalars().all():
            u_res = await db.execute(select(User).where(User.user_id == p.user_id))
            u = u_res.scalar_one_or_none()
            name = escape_html((u.first_name or u.username) if u else str(p.user_id))
            rows.append((name, f"{p.boss_damage:,} DMG"))
    else:
        title = "❄️ Top Snowflake Collectors"
        stmt = select(WinterEventProgress).where(WinterEventProgress.snowflakes_earned > 0).order_by(desc(WinterEventProgress.snowflakes_earned)).limit(10)
        res = await db.execute(stmt)
        rows = []
        for p in res.scalars().all():
            u_res = await db.execute(select(User).where(User.user_id == p.user_id))
            u = u_res.scalar_one_or_none()
            name = escape_html((u.first_name or u.username) if u else str(p.user_id))
            rows.append((name, f"{p.snowflakes_earned:,} ❄️"))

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
# 7. ADMIN EVENT ON/OFF TOGGLE (/toggleevent)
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
        "Live right now (Dec 1 – Dec 25)!"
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
