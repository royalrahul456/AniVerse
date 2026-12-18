from typing import List, Tuple
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

import config
from database.models import User, UserAchievement
from utils.emojis import get_emoji
from utils.formatters import format_blockquote
from handlers.start import get_or_create_user

router = Router()

# (key, title, description, field, target_value, reward_gold)
ACHIEVEMENTS: List[Tuple[str, str, str, str, int, int]] = [
    ("catch_10", "🐣 Rookie Collector", "Catch 10 characters", "total_catches", 10, 1000),
    ("catch_50", "🎒 Dedicated Trainer", "Catch 50 characters", "total_catches", 50, 5000),
    ("catch_200", "👑 Harem Master", "Catch 200 characters", "total_catches", 200, 20000),
    ("gold_25k", "🪙 Coin Hoarder", "Hold 25,000+ Gold", "coins", 25000, 2500),
    ("gold_100k", "💎 AniVerse Tycoon", "Hold 100,000+ Gold", "coins", 100000, 10000),
    ("gold_500k", "🏦 Grand Billionaire", "Hold 500,000+ Gold", "coins", 500000, 35000),
    ("wg_1", "🔤 Wordsmith", "Win 1 WordGuess game", "wordguess_wins", 1, 500),
    ("wg_10", "🧠 Puzzle Genius", "Win 10 WordGuess games", "wordguess_wins", 10, 5000),
    ("wg_25", "🏆 Word Grandmaster", "Win 25 WordGuess games", "wordguess_wins", 25, 15000),
    ("shield_1", "🛡️ Protected", "Block 1 rob with a Rob Shield", "robs_blocked", 1, 1000),
    ("shield_5", "🏰 Untouchable", "Block 5 robs with Rob Shields", "robs_blocked", 5, 5000),
    ("streak_7", "🔥 Weekly Grinder", "Reach a 7-day daily streak", "daily_streak", 7, 3000),
]

ACHIEVEMENTS_PER_PAGE = 6


async def check_and_award_achievements(db: AsyncSession, user: User) -> List[Tuple[str, int]]:
    """Checks all achievement milestones for `user`, unlocks newly reached ones, and awards Gold.
    Returns list of (title, reward_gold) for newly unlocked achievements."""
    res = await db.execute(
        select(UserAchievement.achievement_key).where(UserAchievement.user_id == user.user_id)
    )
    unlocked_keys = set(res.scalars().all())
    newly_unlocked: List[Tuple[str, int]] = []

    for key, title, _, field, target_val, reward in ACHIEVEMENTS:
        if key in unlocked_keys:
            continue
        current_val = getattr(user, field, 0) or 0
        if current_val >= target_val:
            db.add(UserAchievement(user_id=user.user_id, achievement_key=key))
            user.coins = (user.coins or 0) + reward
            unlocked_keys.add(key)
            newly_unlocked.append((title, reward))

    if newly_unlocked:
        await db.commit()
    return newly_unlocked


@router.message(Command("achievements", "ach", "milestones"))
async def cmd_achievements(message: Message, db: AsyncSession):
    await render_achievements(message, db, page=1, is_callback=False)


@router.callback_query(F.data.startswith("ach_page:"))
async def cb_achievements_page(callback: CallbackQuery, db: AsyncSession):
    page = int(callback.data.split(":")[1]) if callback.data.split(":")[1].isdigit() else 1
    await render_achievements(callback, db, page=page, is_callback=True)


async def render_achievements(event, db: AsyncSession, page: int = 1, is_callback: bool = False):
    user_id = event.from_user.id
    user = await get_or_create_user(db, user_id, event.from_user.username, event.from_user.first_name)

    newly = await check_and_award_achievements(db, user)
    res = await db.execute(
        select(UserAchievement.achievement_key).where(UserAchievement.user_id == user_id)
    )
    unlocked_keys = set(res.scalars().all())

    total = len(ACHIEVEMENTS)
    total_pages = max(1, (total + ACHIEVEMENTS_PER_PAGE - 1) // ACHIEVEMENTS_PER_PAGE)
    page = max(1, min(page, total_pages))
    start = (page - 1) * ACHIEVEMENTS_PER_PAGE
    page_items = ACHIEVEMENTS[start:start + ACHIEVEMENTS_PER_PAGE]

    lines = []
    if newly:
        bonus_total = sum(r for _, r in newly)
        lines.append(f"🎉 <b>NEWLY UNLOCKED! (+{bonus_total:,} {config.CURRENCY_NAME})</b>")
        for t, r in newly:
            lines.append(f"   • {t} (+{r:,} 🪙)")
        lines.append("")

    for key, title, desc, field, target_val, reward in page_items:
        cur_val = min(getattr(user, field, 0) or 0, target_val)
        if key in unlocked_keys:
            lines.append(f"✅ <b>{title}</b> — <i>Unlocked (+{reward:,} 🪙)</i>\n   └ {desc}")
        else:
            lines.append(f"🔒 <b>{title}</b> ({cur_val:,}/{target_val:,}) — Reward: <b>{reward:,} 🪙</b>\n   └ {desc}")

    text = (
        f"🏅 <b>ACHIEVEMENTS &amp; MILESTONES</b> ({len(unlocked_keys)}/{total})\n\n"
        + format_blockquote("\n".join(lines))
    )

    builder = InlineKeyboardBuilder()
    if total_pages > 1:
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="◀️ Prev", callback_data=f"ach_page:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"📄 {page}/{total_pages}", callback_data="noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton(text="Next ▶️", callback_data=f"ach_page:{page + 1}"))
        builder.row(*nav)
    builder.row(InlineKeyboardButton(text="🗑️ Close", callback_data="close_menu"))

    if is_callback:
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
        await event.answer()
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())
