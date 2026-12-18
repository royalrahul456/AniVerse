import datetime
import hashlib
from typing import Dict, List, Tuple
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

import config
from database.models import Character, UserCharacter
from utils.emojis import get_emoji, get_plain_emoji
from utils.formatters import format_blockquote, escape_html, get_rarity_emoji
from handlers.start import get_or_create_user

router = Router()

MAX_MARKET_PRICE = 2000

BASE_RARITY_VALUES: Dict[str, int] = {
    "common": 200,
    "rare": 400,
    "epic": 700,
    "legendary": 1000,
    "mythical": 1200,
    "summer": 1400,
    "rainy": 1400,
    "festival": 1450,
    "halloween": 1500,
    "winter": 1500,
    "velora": 1600,
    "iconic": 1700,
    "special edition": 1750,
    "limited edition": 1850,
    "amv": 2000,
    "expensive": 2000,
    "divine": 2000,
    "v.i.p": 2000,
    "vip": 2000,
}
DEFAULT_BASE_VALUE = 1200

HOT_RARITY_POOL = [
    "Common", "Rare", "Epic", "Legendary", "Mythical",
    "Summer", "Rainy", "Festival", "Halloween", "Winter",
    "Velora", "Iconic", "Special Edition", "Limited Edition", "Amv",
]


def get_daily_hot_rarity(now_utc: datetime.datetime = None) -> str:
    """Deterministic daily +25% High-Demand rarity based on IST date."""
    now_utc = now_utc or datetime.datetime.utcnow()
    ist_date = (now_utc + datetime.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d")
    digest = hashlib.sha256(ist_date.encode("utf-8")).hexdigest()
    idx = int(digest[:8], 16) % len(HOT_RARITY_POOL)
    return HOT_RARITY_POOL[idx]


def get_scarcity_multiplier(global_copies: int) -> Tuple[float, str]:
    if global_copies <= 2:
        return 1.50, "🔥 Ultra Scarce (1.5×)"
    if global_copies <= 5:
        return 1.25, "💎 Scarce (1.25×)"
    if global_copies <= 15:
        return 1.00, "📊 Normal (1.0×)"
    return 0.85, "📉 Common Supply (0.85×)"


def calculate_market_price(rarity: str, global_copies: int, hot_rarity: str) -> Tuple[int, str, bool]:
    """Returns (final_price, scarcity_label, is_hot)."""
    r_key = (rarity or "").strip().lower()
    base = BASE_RARITY_VALUES.get(r_key, DEFAULT_BASE_VALUE)
    mult, scarcity_label = get_scarcity_multiplier(global_copies)
    is_hot = r_key == hot_rarity.strip().lower()
    price = int(base * mult)
    if is_hot:
        price = int(price * 1.25)
    return min(MAX_MARKET_PRICE, max(100, price)), scarcity_label, is_hot


async def get_global_copy_counts(db: AsyncSession) -> Dict[int, int]:
    res = await db.execute(
        select(UserCharacter.character_id, func.count(UserCharacter.id)).group_by(UserCharacter.character_id)
    )
    return {cid: cnt for cid, cnt in res.all()}


@router.message(Command("market"))
async def cmd_market(message: Message, db: AsyncSession):
    await render_market_hub(message, db, is_callback=False)


@router.callback_query(F.data == "market_hub")
async def cb_market_hub(callback: CallbackQuery, db: AsyncSession):
    await render_market_hub(callback, db, is_callback=True)


async def render_market_hub(event, db: AsyncSession, is_callback: bool = False):
    user_id = event.from_user.id
    user = await get_or_create_user(db, user_id, event.from_user.username, event.from_user.first_name)

    hot_rarity = get_daily_hot_rarity()
    hot_emoji = get_rarity_emoji(hot_rarity)
    copy_counts = await get_global_copy_counts(db)

    chars_res = await db.execute(select(Character))
    all_chars = chars_res.scalars().all()

    valued: List[Tuple[int, Character, int]] = []
    for c in all_chars:
        cnt = copy_counts.get(c.id, 0)
        price, _, _ = calculate_market_price(c.rarity, cnt, hot_rarity)
        valued.append((price, c, cnt))
    valued.sort(key=lambda x: (-x[0], x[1].id))

    top_lines = []
    for idx, (price, c, cnt) in enumerate(valued[:5], 1):
        r_em = get_rarity_emoji(c.rarity)
        top_lines.append(
            f"{idx}. {r_em} <b>{escape_html(c.name)}</b> (<code>#{c.id}</code>) — <b>{price:,} 🪙</b> <i>({cnt} owned)</i>"
        )
    top_block = "\n".join(top_lines) if top_lines else "<i>No characters in database yet.</i>"

    text = (
        "📈 <b>ANIVERSE CHARACTER MARKET</b>\n\n"
        + format_blockquote(
            f"🔥 <b>Today's Hot Rarity (+25% Sell Bonus):</b> {hot_emoji} <b>{hot_rarity}</b>\n"
            f"{config.CURRENCY_EMOJI} <b>Your Balance:</b> {user.coins:,} {config.CURRENCY_NAME}\n\n"
            f"💎 <b>Top Valued Characters Today:</b>\n{top_block}\n\n"
            "<i>Use <code>/sell &lt;char_id&gt;</code> to sell a character, or <code>/sell dupes</code> to sell all extra copies!</i>"
        )
    )

    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="♻️ Sell All Dupes", callback_data="market_dupes_preview"),
        InlineKeyboardButton(text="💎 My Top Values", callback_data="market_my_values"),
    )
    builder.row(InlineKeyboardButton(text="🗑️ Close", callback_data="close_menu"))

    if is_callback:
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
        await event.answer()
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data == "market_my_values")
async def cb_market_my_values(callback: CallbackQuery, db: AsyncSession):
    user_id = callback.from_user.id
    hot_rarity = get_daily_hot_rarity()
    copy_counts = await get_global_copy_counts(db)

    res = await db.execute(
        select(Character, func.count(UserCharacter.id))
        .join(UserCharacter, UserCharacter.character_id == Character.id)
        .where(UserCharacter.user_id == user_id)
        .group_by(Character.id)
    )
    rows = res.all()

    scored = []
    total_portfolio = 0
    for c, user_cnt in rows:
        price, _, is_hot = calculate_market_price(c.rarity, copy_counts.get(c.id, 0), hot_rarity)
        total_portfolio += price * user_cnt
        scored.append((price, c, user_cnt, is_hot))
    scored.sort(key=lambda x: (-x[0], x[1].id))

    lines = [f"💰 <b>Total Harem Value:</b> <b>{total_portfolio:,} {config.CURRENCY_NAME}</b>\n"]
    for idx, (price, c, user_cnt, is_hot) in enumerate(scored[:8], 1):
        r_em = get_rarity_emoji(c.rarity)
        hot_tag = " 🔥" if is_hot else ""
        lines.append(
            f"{idx}. {r_em} <b>{escape_html(c.name)}</b> (<code>#{c.id}</code>) ×{user_cnt} — <b>{price:,} 🪙</b>{hot_tag}"
        )
    if not rows:
        lines.append("<i>You don't own any characters yet!</i>")

    text = "💎 <b>YOUR TOP VALUED CHARACTERS</b>\n\n" + format_blockquote("\n".join(lines))
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="♻️ Sell All Dupes", callback_data="market_dupes_preview"))
    builder.row(InlineKeyboardButton(text="◀️ Back to Market", callback_data="market_hub"))
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
    await callback.answer()


@router.message(Command("sell"))
async def cmd_sell(message: Message, db: AsyncSession):
    parts = (message.text or "").strip().split()
    user_id = message.from_user.id
    await get_or_create_user(db, user_id, message.from_user.username, message.from_user.first_name)

    if len(parts) < 2:
        await message.reply(
            "📈 <b>QUICK-SELL USAGE</b>\n\n"
            + format_blockquote(
                "• <code>/sell &lt;char_id&gt;</code> — Preview &amp; sell 1 copy for live Market Gold\n"
                "• <code>/sell dupes</code> — Sell all extra duplicate copies (keeps 1 of each)\n"
                "• <code>/market</code> — View daily Hot Rarity (+25%) &amp; top values"
            ),
            parse_mode="HTML"
        )
        return

    arg = parts[1].strip().lower()
    if arg in ("dupes", "dupe", "duplicates"):
        await render_dupes_preview(message, db, is_callback=False)
        return

    if not arg.isdigit():
        await message.reply(f"{get_emoji('error')} Please provide a valid character ID or <code>dupes</code>.", parse_mode="HTML")
        return

    char_id = int(arg)
    char = await db.get(Character, char_id)
    if not char:
        await message.reply(f"{get_emoji('error')} Character <b>#{char_id}</b> not found!", parse_mode="HTML")
        return

    owned_count = (await db.execute(
        select(func.count(UserCharacter.id)).where(
            UserCharacter.user_id == user_id,
            UserCharacter.character_id == char_id
        )
    )).scalar() or 0

    if owned_count <= 0:
        await message.reply(f"{get_emoji('error')} You don't own <b>#{char_id} {escape_html(char.name)}</b>!", parse_mode="HTML")
        return

    copy_counts = await get_global_copy_counts(db)
    hot_rarity = get_daily_hot_rarity()
    price, scarcity_label, is_hot = calculate_market_price(char.rarity, copy_counts.get(char_id, 0), hot_rarity)
    r_em = get_rarity_emoji(char.rarity)

    hot_line = f"\n🔥 <b>Hot Rarity Bonus:</b> +25% Active!" if is_hot else ""
    text = (
        f"💰 <b>SELL CHARACTER PREVIEW</b>\n\n"
        + format_blockquote(
            f"🆔 <b>Character:</b> #{char.id} — <b>{escape_html(char.name)}</b>\n"
            f"📺 <b>Anime:</b> {escape_html(char.anime)}\n"
            f"💎 <b>Rarity:</b> {r_em} {escape_html(char.rarity)}\n"
            f"📊 <b>Scarcity:</b> {scarcity_label}{hot_line}\n"
            f"🎒 <b>You Own:</b> {owned_count} cop{'y' if owned_count == 1 else 'ies'}\n\n"
            f"{config.CURRENCY_EMOJI} <b>Market Offer (1 Copy):</b> <b>{price:,} {config.CURRENCY_NAME}</b>"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=f"💰 Confirm Sell (+{price:,} 🪙)", callback_data=f"sell_confirm:{char.id}"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="close_menu"),
    )
    await message.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("sell_confirm:"))
async def cb_sell_confirm(callback: CallbackQuery, db: AsyncSession):
    char_id = int(callback.data.split(":")[1])
    user_id = callback.from_user.id

    uc_res = await db.execute(
        select(UserCharacter).where(
            UserCharacter.user_id == user_id,
            UserCharacter.character_id == char_id
        ).limit(1)
    )
    uc = uc_res.scalar_one_or_none()
    if not uc:
        await callback.answer(f"{get_plain_emoji('error')} You no longer own this character!", show_alert=True)
        return

    char = await db.get(Character, char_id)
    copy_counts = await get_global_copy_counts(db)
    hot_rarity = get_daily_hot_rarity()
    price, _, _ = calculate_market_price(char.rarity if char else "Common", copy_counts.get(char_id, 0), hot_rarity)

    user = await get_or_create_user(db, user_id, callback.from_user.username, callback.from_user.first_name)
    await db.delete(uc)

    if user.favorite_character_id == char_id:
        rem = (await db.execute(
            select(func.count(UserCharacter.id)).where(
                UserCharacter.user_id == user_id,
                UserCharacter.character_id == char_id,
                UserCharacter.id != uc.id
            )
        )).scalar() or 0
        if rem == 0:
            user.favorite_character_id = None

    user.coins += price
    await db.commit()

    char_name = char.name if char else f"#{char_id}"
    await callback.answer(f"{get_plain_emoji('coin')} Sold {char_name} for +{price:,} Gold!", show_alert=True)
    text = (
        f"{get_emoji('success')} <b>CHARACTER SOLD!</b>\n\n"
        + format_blockquote(
            f"🆔 <b>Sold:</b> #{char_id} — <b>{escape_html(char_name)}</b>\n"
            f"{config.CURRENCY_EMOJI} <b>Received:</b> <b>+{price:,} {config.CURRENCY_NAME}</b>\n"
            f"💳 <b>New Balance:</b> {user.coins:,} {config.CURRENCY_NAME}"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📈 Open Market", callback_data="market_hub"))
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data == "market_dupes_preview")
async def cb_market_dupes_preview(callback: CallbackQuery, db: AsyncSession):
    await render_dupes_preview(callback, db, is_callback=True)


async def render_dupes_preview(event, db: AsyncSession, is_callback: bool = False):
    user_id = event.from_user.id
    hot_rarity = get_daily_hot_rarity()
    copy_counts = await get_global_copy_counts(db)

    res = await db.execute(
        select(Character, func.count(UserCharacter.id))
        .join(UserCharacter, UserCharacter.character_id == Character.id)
        .where(UserCharacter.user_id == user_id)
        .group_by(Character.id)
        .having(func.count(UserCharacter.id) > 1)
    )
    dupe_rows = res.all()

    total_dupes = 0
    total_gold = 0
    for c, cnt in dupe_rows:
        extra = cnt - 1
        price, _, _ = calculate_market_price(c.rarity, copy_counts.get(c.id, 0), hot_rarity)
        total_dupes += extra
        total_gold += extra * price

    if total_dupes == 0:
        msg = f"{get_plain_emoji('info')} You have no duplicate characters to sell!"
        if is_callback:
            await event.answer(msg, show_alert=True)
        else:
            await event.reply(f"{get_emoji('info')} You have no duplicate characters to sell!")
        return

    text = (
        "♻️ <b>SELL ALL DUPLICATES</b>\n\n"
        + format_blockquote(
            f"📦 <b>Duplicate Copies Found:</b> <b>{total_dupes}</b> (across {len(dupe_rows)} characters)\n"
            f"🛡️ <b>Safe Keep:</b> Keeps <b>1 copy</b> of every character in your harem\n"
            f"🔥 <b>Hot Rarity ({hot_rarity}):</b> +25% bonus included\n\n"
            f"{config.CURRENCY_EMOJI} <b>Total Payout:</b> <b>{total_gold:,} {config.CURRENCY_NAME}</b>"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text=f"💰 Sell {total_dupes} Dupes (+{total_gold:,} 🪙)", callback_data="market_dupes_confirm"),
        InlineKeyboardButton(text="❌ Cancel", callback_data="market_hub"),
    )

    if is_callback:
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
        await event.answer()
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data == "market_dupes_confirm")
async def cb_market_dupes_confirm(callback: CallbackQuery, db: AsyncSession):
    user_id = callback.from_user.id
    hot_rarity = get_daily_hot_rarity()
    copy_counts = await get_global_copy_counts(db)

    res = await db.execute(
        select(UserCharacter, Character)
        .join(Character, UserCharacter.character_id == Character.id)
        .where(UserCharacter.user_id == user_id)
        .order_by(UserCharacter.character_id, UserCharacter.id)
    )
    rows = res.all()

    seen_chars = set()
    to_delete: List[UserCharacter] = []
    total_gold = 0

    for uc, char in rows:
        if uc.character_id not in seen_chars:
            seen_chars.add(uc.character_id)
            continue
        price, _, _ = calculate_market_price(char.rarity, copy_counts.get(char.id, 0), hot_rarity)
        total_gold += price
        to_delete.append(uc)

    if not to_delete:
        await callback.answer(f"{get_plain_emoji('warning')} No duplicates left to sell!", show_alert=True)
        return

    user = await get_or_create_user(db, user_id, callback.from_user.username, callback.from_user.first_name)
    for uc in to_delete:
        await db.delete(uc)
    user.coins += total_gold
    await db.commit()

    await callback.answer(
        f"{get_plain_emoji('party')} Sold {len(to_delete)} duplicates for +{total_gold:,} Gold!",
        show_alert=True
    )
    text = (
        f"{get_emoji('party')} <b>DUPLICATES SOLD!</b>\n\n"
        + format_blockquote(
            f"📦 <b>Copies Sold:</b> {len(to_delete)}\n"
            f"{config.CURRENCY_EMOJI} <b>Earned:</b> <b>+{total_gold:,} {config.CURRENCY_NAME}</b>\n"
            f"💳 <b>New Balance:</b> {user.coins:,} {config.CURRENCY_NAME}"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📈 Back to Market", callback_data="market_hub"))
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
