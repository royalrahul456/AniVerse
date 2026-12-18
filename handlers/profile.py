from utils.emojis import get_emoji, get_plain_emoji
import random
import math
import datetime
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InputMediaPhoto, InputMediaVideo, InputMediaAnimation, InlineKeyboardButton
from aiogram.exceptions import TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc, or_
from sqlalchemy.orm import joinedload
import config
from database.models import User, Character, UserCharacter, RarityType
from utils.formatters import format_blockquote, get_rarity_emoji, escape_html, format_coins
from utils.claim import check_claim_cooldown, record_claim, check_vip_claim_cooldown, record_vip_claim
from utils.settings import get_cover_media
from keyboards.inline import (
    get_harem_keyboard, 
    get_rarity_selection_menu_keyboard,
    get_list_pagination_keyboard,
    get_check_character_keyboard,
    get_check_back_keyboard,
    get_back_to_hub_keyboard,
    get_showcase_keyboard,
    get_profile_keyboard,
    get_achievements_keyboard,
    get_leaderboard_keyboard,
    get_harem_sorting_keyboard
)
from handlers.start import get_or_create_user
from utils.emoji_patch import strip_tg_emojis

router = Router()

PAGE_SIZE = 12
DEFAULT_CHAR_PHOTO = "https://cdn.pixabay.com/photo/2022/12/01/04/35/anime-7628313_1280.jpg"

def get_harem_owner_id(message) -> int:
    """Extract owner's Telegram ID from the tg://user?id= link entity in the caption."""
    if not message:
        return None
    entities = message.caption_entities if message.caption_entities else message.entities
    if entities:
        for ent in entities:
            if ent.type == "text_link" and ent.url and ent.url.startswith("tg://user?id="):
                try:
                    return int(ent.url.split("id=")[1])
                except Exception:
                    pass
    return None

async def get_all_rarity_items(db: AsyncSession):
    items = [("All", "🌐 View All")]
    seen = set()
    for r_name, r_info in config.RARITY_CONFIG.items():
        items.append((r_name, f"{r_info['emoji']} {r_name}"))
        seen.add(r_name.lower())

    stmt = select(RarityType)
    res = await db.execute(stmt)
    db_rarities = res.scalars().all()
    for dr in db_rarities:
        if dr.name.lower() not in seen:
            items.append((dr.name, f"{dr.emoji} {dr.name}"))
            seen.add(dr.name.lower())
            
    return items

async def get_user_harem_cover(user: User, db: AsyncSession) -> str:
    if user and user.favorite_character_id:
        stmt = select(UserCharacter).where(UserCharacter.user_id == user.user_id, UserCharacter.character_id == user.favorite_character_id).limit(1)
        res = await db.execute(stmt)
        if res.scalar_one_or_none():
            char_stmt = select(Character).where(Character.id == user.favorite_character_id)
            char_res = await db.execute(char_stmt)
            char = char_res.scalar_one_or_none()
            if char and char.image_url:
                return char.image_url
    return get_cover_media("dex")

def make_safe_caption(text: str, max_limit: int = 1020) -> str:
    """Ensures caption strictly fits within Telegram's 1024 character limit
    without truncating or corrupting HTML tags."""
    if not text or len(text) <= max_limit:
        return text
    # 1. Strip <tg-emoji> tags to convert custom emojis to Unicode emojis, shrinking text by 50-70%
    stripped = strip_tg_emojis(text)
    if len(stripped) <= max_limit:
        return stripped
    # 2. If still over limit, truncate cleanly at newline boundary
    cut_idx = stripped.rfind("\n", 0, max_limit - 4)
    if cut_idx > 0:
        truncated = stripped[:cut_idx] + "\n..."
    else:
        truncated = stripped[:max_limit - 4] + "..."
    # 3. Close any open HTML tags cleanly
    for tag in ["b", "i", "code", "blockquote", "s", "u"]:
        open_count = truncated.count(f"<{tag}>") + truncated.count(f"<{tag} ")
        close_count = truncated.count(f"</{tag}>")
        if open_count > close_count:
            truncated += f"</{tag}>" * (open_count - close_count)
    return truncated

async def send_or_edit_harem(message_obj, cover_media: str, text: str, reply_markup, is_callback: bool):
    # Telegram media caption character limit is 1024
    safe_caption = make_safe_caption(text)

    if is_callback:
        # If current message already has media or caption, try editing caption first for instant response
        has_media = bool(
            getattr(message_obj, "photo", None)
            or getattr(message_obj, "video", None)
            or getattr(message_obj, "animation", None)
            or getattr(message_obj, "caption", None)
        )
        if has_media:
            try:
                await message_obj.edit_caption(caption=safe_caption, reply_markup=reply_markup, parse_mode="HTML")
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():
                    return
            except Exception:
                pass

        if cover_media:
            for media_cls in (InputMediaPhoto, InputMediaVideo, InputMediaAnimation):
                try:
                    await message_obj.edit_media(media_cls(media=cover_media, caption=safe_caption, parse_mode="HTML"), reply_markup=reply_markup)
                    return
                except TelegramBadRequest as e:
                    if "not modified" in str(e).lower():
                        return
                except Exception:
                    continue

        if has_media:
            try:
                await message_obj.edit_caption(caption=safe_caption, reply_markup=reply_markup, parse_mode="HTML")
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():
                    return
            except Exception:
                pass

        try:
            await message_obj.edit_text(text, parse_mode="HTML", reply_markup=reply_markup)
            return
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                return
        except Exception:
            pass

    if cover_media:
        try:
            await message_obj.reply_photo(cover_media, caption=safe_caption, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception:
            try:
                await message_obj.reply_video(cover_media, caption=safe_caption, parse_mode="HTML", reply_markup=reply_markup)
                return
            except Exception:
                try:
                    await message_obj.reply_animation(cover_media, caption=safe_caption, parse_mode="HTML", reply_markup=reply_markup)
                    return
                except Exception:
                    pass
    await message_obj.reply(text, parse_mode="HTML", reply_markup=reply_markup)

@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery):
    try:
        await callback.answer()
    except Exception:
        pass

# Rarity menu is handled dynamically in cb_bag now

@router.message(Command("fav", "favorite"))
async def cmd_fav(message: Message, db: AsyncSession):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().isdigit():
        await message.reply(
            f"{get_emoji('warning')} <b>Usage Format:</b> <code>/fav &lt;character_id&gt;</code>\n\n"
            + format_blockquote("Please provide only the numeric character ID!\n<b>Example:</b> <code>/fav 1</code>"),
            parse_mode="HTML"
        )
        return

    char_id = int(parts[1].strip())
    user = await get_or_create_user(db, message.from_user.id, message.from_user.username, message.from_user.first_name)

    stmt = select(UserCharacter, Character).join(Character).where(UserCharacter.user_id == user.user_id, Character.id == char_id)
    res = await db.execute(stmt)
    item = res.first()

    if not item:
        await message.reply(f"{get_emoji('error')} You don't own any character with ID <b>#{char_id}</b> in your harem!", parse_mode="HTML")
        return

    uc, char = item
    user.favorite_character_id = char.id
    await db.commit()

    r_emoji = get_rarity_emoji(char.rarity)
    card = (
        f"🌟 <b>FAVORITE HAREM CHARACTER UPDATED!</b> 🌟\n\n"
        + format_blockquote(
            f"{get_emoji('id')} <b>ID:</b> #{char.id}\n"
            f"{get_emoji('user')} <b>Favorite:</b> <b>{escape_html(char.name)}</b> [{char.anime}]\n"
            f"{r_emoji} <b>Rarity:</b> {r_emoji} {char.rarity}\n\n"
            f"🖼️ This character's photo will now be used as your custom <b>Harem Cover Banner</b>!"
        )
    )
    photo = char.image_url if char.image_url else get_cover_media()
    try:
        await message.reply_photo(photo, caption=card, parse_mode="HTML")
    except Exception:
        try:
            await message.reply_video(photo, caption=card, parse_mode="HTML")
        except Exception:
            await message.reply(card, parse_mode="HTML")

async def build_profile_card(user: User, db: AsyncSession) -> str:
    THEME_CONFIGS = {
        "default": {
            "top_border": f"╭──「 {get_emoji('trophy')} Profile 」",
            "bullet": "├─➩",
            "progress_filled": "▰",
            "progress_empty": "▱",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        },
        "sakura": {
            "top_border": "╭───「 🌸 Sakura Profile 」───╮",
            "bullet": "├─🌸",
            "progress_filled": "🌸",
            "progress_empty": "💮",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        },
        "gold": {
            "top_border": f"╭───「 {get_emoji('crown')} Gold VIP Profile 」───╮",
            "bullet": "├─👑",
            "progress_filled": "🪙",
            "progress_empty": "🔸",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        },
        "cosmic": {
            "top_border": "╭───「 🌌 Cosmic Profile 」───╮",
            "bullet": "├─🌌",
            "progress_filled": "⭐",
            "progress_empty": "🌑",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        },
        "dark": {
            "top_border": "╭───「 🦇 Dark Knight Profile 」───╮",
            "bullet": "├─🦇",
            "progress_filled": "🖤",
            "progress_empty": "🌑",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        },
        "cyber": {
            "top_border": "╭───「 👾 Neon Cyber Profile 」───╮",
            "bullet": "├─👾",
            "progress_filled": "🔲",
            "progress_empty": "🔳",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        },
        "phoenix": {
            "top_border": "╭───「 🐦‍🔥 Phoenix Profile 」───╮",
            "bullet": "├─🔥",
            "progress_filled": "🔴",
            "progress_empty": "🔸",
            "rarity_header": "╭─ Rarity Breakdown ─",
            "rarity_footer": "╰───────────────────",
            "rank_header": "╭─ Global Rank ─",
            "rank_footer": "╰───────────────────",
            "prem_header": "╭─ Premium Status ─",
            "prem_footer": "╰───────────────────"
        }
    }

    t_key = (user.selected_theme or "default").lower()
    if t_key not in THEME_CONFIGS:
        t_key = "default"
    cfg = THEME_CONFIGS[t_key]

    total_db_chars = (await db.execute(select(func.count(Character.id)))).scalar() or 1

    unique_owned = (await db.execute(
        select(func.count(func.distinct(UserCharacter.character_id)))
        .where(UserCharacter.user_id == user.user_id)
    )).scalar() or 0

    total_snatches = (await db.execute(
        select(func.count(UserCharacter.id))
        .where(UserCharacter.user_id == user.user_id)
    )).scalar() or 0

    harem_pct = (unique_owned / total_db_chars) * 100

    filled = min(10, max(0, int(10 * (unique_owned / total_db_chars))))
    progress_bar = cfg["progress_filled"] * filled + cfg["progress_empty"] * (10 - filled)

    rarity_stmt = (
        select(Character.rarity, func.count(func.distinct(UserCharacter.character_id)))
        .join(UserCharacter, UserCharacter.character_id == Character.id)
        .where(UserCharacter.user_id == user.user_id)
        .group_by(Character.rarity)
    )
    rarity_res = await db.execute(rarity_stmt)
    rarity_counts = list(rarity_res.all())
    rarity_counts.sort(key=lambda x: (x[1], x[0]), reverse=True)

    bullet = cfg["bullet"]
    breakdown_lines = []
    for r_name, r_cnt in rarity_counts:
        emoji = get_rarity_emoji(r_name)
        breakdown_lines.append(f"{bullet} {emoji} {r_name}: <b>{r_cnt}</b>")
    breakdown_text = "\n".join(breakdown_lines) if breakdown_lines else f"{bullet} ⚪️ No characters yet!"

    rank_stmt = (
        select(User.user_id)
        .join(UserCharacter, UserCharacter.user_id == User.user_id)
        .group_by(User.user_id)
        .order_by(desc(func.count(UserCharacter.id)))
    )
    rank_res = await db.execute(rank_stmt)
    all_ranks = rank_res.scalars().all()
    position = "Unranked"
    if unique_owned > 0:
        position = f"#{len(all_ranks)}"
        for idx, uid in enumerate(all_ranks):
            if uid == user.user_id:
                position = f"#{idx + 1}"
                break

    now = datetime.datetime.utcnow()
    is_developer_user = user.user_id in getattr(config, "DEVELOPER_IDS", [])
    is_owner_user = user.user_id in getattr(config, "OWNER_IDS", config.ADMIN_IDS[:1])
    is_coowner_user = user.user_id in getattr(config, "COOWNER_IDS", [])
    is_premium = (user.premium_until and user.premium_until > now) or is_owner_user or is_coowner_user or is_developer_user
    if is_developer_user:
        premium_line = f"{bullet} 🛠️ Lifetime Developer VIP"
        tag_line = f"{bullet} 🏷️ Tag: {escape_html(user.premium_tag or 'Developer')}"
    elif is_owner_user:
        premium_line = f"{bullet} {get_emoji('crown')} Lifetime Owner VIP"
        tag_line = f"{bullet} 🏷️ Tag: {escape_html(user.premium_tag or 'Owner')}"
    elif is_coowner_user:
        premium_line = f"{bullet} {get_emoji('crown')} Lifetime Co-Owner VIP"
        tag_line = f"{bullet} 🏷️ Tag: {escape_html(user.premium_tag or 'Co-Owner')}"
    elif is_premium:
        delta = user.premium_until - now
        days = delta.days
        hours = delta.seconds // 3600
        premium_line = f"{bullet} {get_emoji('crown')} Premium Active ({days}d {hours}h left)"
        tag_line = f"{bullet} 🏷️ Tag: {escape_html(user.premium_tag or 'None')}"
    else:
        premium_line = f"{bullet} {get_emoji('error')} Premium Inactive"
        tag_line = f"{bullet} 🏷️ Tag: None"

    card = (
        f"{cfg['top_border']}\n"
        f"{bullet} 🏓 User: {escape_html(user.first_name)}\n"
        f"{bullet} {get_emoji('id')} ID: {user.user_id}\n"
        f"{bullet} {get_emoji('coin')} Balance: {user.coins:,}\n"
        f"{bullet} {get_emoji('energy')} Characters: {unique_owned} (Total Snatches: {total_snatches})\n"
        f"{bullet} 🌍 Harem: {unique_owned}/{total_db_chars} ({harem_pct:.3f}%)\n"
        f"{bullet} {get_emoji('gift')} Progress:\n"
        f"╰         {progress_bar}\n\n"
        f"{cfg['rarity_header']}\n"
        f"{breakdown_text}\n"
        f"{cfg['rarity_footer']}\n\n"
        f"{cfg['rank_header']}\n"
        f"{bullet} {get_emoji('trophy')} Position: {position}\n"
        f"{cfg['rank_footer']}\n"
        f"{cfg['prem_header']}\n"
        f"{premium_line}\n"
        f"{tag_line}\n"
        f"{cfg['prem_footer']}"
    )
    return card

@router.message(Command("profile"))
async def cmd_profile(message: Message, db: AsyncSession):
    target_user_id = message.from_user.id
    target_username = message.from_user.username
    target_first_name = message.from_user.first_name
    is_owner = message.from_user and message.from_user.id in config.ADMIN_IDS

    # Target user lookup is ONLY allowed for bot owner/admin
    if is_owner:
        if message.reply_to_message and message.reply_to_message.from_user and not message.reply_to_message.from_user.is_bot:
            target_user_id = message.reply_to_message.from_user.id
            target_username = message.reply_to_message.from_user.username
            target_first_name = message.reply_to_message.from_user.first_name
        else:
            parts = message.text.strip().split()
            if len(parts) > 1:
                arg = parts[1].strip()
                if arg.isdigit():
                    target_user_id = int(arg)
                elif arg.startswith("@"):
                    stmt = select(User).where(User.username.ilike(arg[1:]))
                    res = await db.execute(stmt)
                    u = res.scalar_one_or_none()
                    if u:
                        target_user_id = u.user_id
                        target_username = u.username
                        target_first_name = u.first_name

    user = await get_or_create_user(db, target_user_id, target_username, target_first_name)
    text = await build_profile_card(user, db)
    cover_photo = await get_user_harem_cover(user, db)
    is_group = message.chat.type != "private"
    bot_user = await message.bot.get_me()
    kb = get_profile_keyboard(user_id=target_user_id, is_group=is_group, bot_username=bot_user.username)
    await send_or_edit_harem(message, cover_photo, text, kb, is_callback=False)

@router.callback_query(F.data.startswith("profile_view_") | (F.data == "dm_profile"))
async def cb_profile(callback: CallbackQuery, db: AsyncSession):
    is_owner = callback.from_user and callback.from_user.id in config.ADMIN_IDS
    if callback.data.startswith("profile_view_"):
        target_id = int(callback.data.split("_")[2])
        if target_id != callback.from_user.id and not is_owner:
            target_id = callback.from_user.id
    else:
        target_id = callback.from_user.id
    user = await get_or_create_user(db, target_id, callback.from_user.username, callback.from_user.first_name)
    text = await build_profile_card(user, db)
    cover_photo = await get_user_harem_cover(user, db)
    is_group = callback.message.chat.type != "private"
    bot_user = await callback.bot.get_me()
    kb = get_profile_keyboard(user_id=target_id, is_group=is_group, bot_username=bot_user.username)
    await send_or_edit_harem(callback.message, cover_photo, text, kb, is_callback=True)
    try:
        await callback.answer()
    except Exception:
        pass

@router.message(Command("harem", "bag"))
async def cmd_harem(message: Message, db: AsyncSession):
    target_user_id = message.from_user.id
    page = 1
    rarity = "All"
    sort_by = "anime"
    is_owner = message.from_user and message.from_user.id in config.ADMIN_IDS

    # Target user lookup is ONLY allowed for bot owner/admin
    if is_owner and message.reply_to_message and message.reply_to_message.from_user and not message.reply_to_message.from_user.is_bot:
        target_user_id = message.reply_to_message.from_user.id

    parts = message.text.strip().split()
    if len(parts) > 1:
        for p in parts[1:]:
            p_clean = p.strip()
            if p_clean.isdigit():
                val = int(p_clean)
                if val > 100000 and is_owner:
                    target_user_id = val
                else:
                    page = max(1, val)
            elif p_clean.startswith("@") and is_owner:
                uname = p_clean[1:]
                stmt = select(User).where(User.username.ilike(uname))
                res = await db.execute(stmt)
                u = res.scalar_one_or_none()
                if u:
                    target_user_id = u.user_id
            elif p_clean.lower() in ["anime", "id", "name", "rarity"]:
                sort_by = p_clean.lower()
            else:
                rarity = p_clean.title()

    await render_bag_page(target_user_id, rarity, page, sort_by, message, db, is_callback=False)

@router.callback_query(F.data.startswith("dm_bag_"))
async def cb_bag(callback: CallbackQuery, db: AsyncSession):
    parts = callback.data.split("_")
    
    # 1. Sort Menu request: dm_bag_sort_menu_{user_id}_{rarity}_{page}_{sort_by}
    if "sort" in parts and "menu" in parts:
        idx = parts.index("menu")
        rem = parts[idx+1:]
        owner_id = int(rem[0]) if len(rem) >= 1 and rem[0].isdigit() else callback.from_user.id
        rarity = rem[1] if len(rem) >= 2 else "All"
        page = int(rem[2]) if len(rem) >= 3 and rem[2].isdigit() else 1
        sort_by = rem[3] if len(rem) >= 4 else "anime"

        text = (
            "⇅ <b>SORT HAREM COLLECTION</b>\n\n"
            + format_blockquote("Choose how you would like to sort the characters displayed in your Harem:")
        )
        kb = get_harem_sorting_keyboard(owner_id, rarity, page, sort_by)
        user_stmt = select(User).where(User.user_id == owner_id)
        user_res = await db.execute(user_stmt)
        user = user_res.scalar_one_or_none()
        cover_photo = await get_user_harem_cover(user, db)
        await send_or_edit_harem(callback.message, cover_photo, text, kb, is_callback=True)
        try:
            await callback.answer()
        except Exception:
            pass
        return

    # 2. Rarity Filter Menu request: dm_bag_rarity_menu_{user_id}_{sort_by}
    if "rarity" in parts and "menu" in parts:
        idx = parts.index("menu")
        rem = parts[idx+1:]
        owner_id = int(rem[0]) if len(rem) >= 1 and rem[0].isdigit() else callback.from_user.id
        sort_by = rem[1] if len(rem) >= 2 else "anime"

        rarity_items = await get_all_rarity_items(db)
        text = (
            "🔍 <b>FILTER HAREM BY RARITY TIER</b>\n\n"
            + format_blockquote("Select a rarity tier below to view characters belonging exclusively to that category:")
        )
        kb = get_rarity_selection_menu_keyboard(owner_id, rarity_items, sort_by)
        user_stmt = select(User).where(User.user_id == owner_id)
        user_res = await db.execute(user_stmt)
        user = user_res.scalar_one_or_none()
        cover_photo = await get_user_harem_cover(user, db)
        await send_or_edit_harem(callback.message, cover_photo, text, kb, is_callback=True)
        try:
            await callback.answer()
        except Exception:
            pass
        return

    # 3. Standard bag pagination / view request: dm_bag_{user_id}_{rarity}_{page}_{sort_by}
    owner_id = callback.from_user.id
    rarity = "All"
    page = 1
    sort_by = "anime"
    is_owner = callback.from_user and callback.from_user.id in config.ADMIN_IDS

    if len(parts) >= 6 and parts[2].isdigit():
        req_id = int(parts[2])
        owner_id = req_id if (req_id == callback.from_user.id or is_owner) else callback.from_user.id
        rarity = parts[3]
        page = int(parts[4])
        sort_by = parts[5]
    elif len(parts) >= 5 and parts[2].isdigit():
        req_id = int(parts[2])
        owner_id = req_id if (req_id == callback.from_user.id or is_owner) else callback.from_user.id
        rarity = parts[3]
        page = int(parts[4])
        sort_by = "anime"
    elif len(parts) >= 4:
        if parts[2].isdigit():
            req_id = int(parts[2])
            owner_id = req_id if (req_id == callback.from_user.id or is_owner) else callback.from_user.id
            page = int(parts[3])
        else:
            rarity = parts[2]
            page = int(parts[3])

    await render_bag_page(owner_id, rarity, page, sort_by, callback.message, db, is_callback=True)
    try:
        await callback.answer()
    except Exception:
        pass

async def render_bag_page(user_id: int, rarity: str, page: int, sort_by: str, message_obj, db: AsyncSession, is_callback: bool = False):
    u_stmt = select(User).where(User.user_id == user_id)
    u_res = await db.execute(u_stmt)
    user = u_res.scalar_one_or_none()
    
    owner_name = escape_html(user.first_name) if (user and user.first_name) else "Trainer"
    owner_header = f'⭐ <b><a href="tg://user?id={user_id}">{owner_name}</a>\'s Harem</b> ⭐'
    cover_photo = await get_user_harem_cover(user, db)

    stmt = (
        select(
            Character.anime,
            Character.id,
            Character.name,
            Character.rarity,
            func.count(UserCharacter.id).label("user_count")
        )
        .join(UserCharacter, UserCharacter.character_id == Character.id)
        .where(UserCharacter.user_id == user_id)
    )

    if rarity.lower() != "all":
        stmt = stmt.where(Character.rarity.ilike(rarity))

    stmt = stmt.group_by(Character.id)

    if sort_by.lower() == "id":
        stmt = stmt.order_by(Character.id)
    elif sort_by.lower() == "name":
        stmt = stmt.order_by(Character.name)
    elif sort_by.lower() == "rarity":
        stmt = stmt.order_by(Character.rarity, Character.id)
    else:
        sort_by = "anime"
        stmt = stmt.order_by(Character.anime, Character.id)

    res = await db.execute(stmt)
    user_owned_rows = res.all()

    if not user_owned_rows:
        text = (
            f"{owner_header} — Page 1/1\n\n"
            + format_blockquote(f"Your harem collection for tier [{rarity.upper()}] is currently empty!\nCatch wild characters or open mystery boxes in the shop.")
        )
        kb = get_harem_keyboard(user_id, 1, 1, rarity, sort_by)
        await send_or_edit_harem(message_obj, cover_photo, text, kb, is_callback)
        return

    if sort_by == "anime":
        anime_groups = {}
        for anime, c_id, c_name, c_rarity, u_cnt in user_owned_rows:
            if anime not in anime_groups:
                anime_groups[anime] = []
            anime_groups[anime].append((c_id, c_name, c_rarity, u_cnt))

        total_anime_shows = len(anime_groups)
        per_page_anime = 3
        max_page = max(1, math.ceil(total_anime_shows / per_page_anime))
        page = max(1, min(page, max_page))

        anime_keys = list(anime_groups.keys())
        start_idx = (page - 1) * per_page_anime
        page_anime_keys = anime_keys[start_idx:start_idx + per_page_anime]

        anime_totals_res = await db.execute(select(Character.anime, func.count(Character.id)).group_by(Character.anime))
        anime_db_totals = {an: cnt for an, cnt in anime_totals_res.all()}

        lines = [f"{owner_header} — Page {page}/{max_page}\n"]
        for an_title in page_anime_keys:
            char_list = anime_groups[an_title]
            owned_in_anime = len(char_list)
            total_in_anime = anime_db_totals.get(an_title, owned_in_anime)
            lines.append(f"\n<b>{escape_html(an_title)} {owned_in_anime}/{total_in_anime}</b>")
            for c_id, c_name, c_rarity, u_cnt in char_list:
                r_emoji = get_rarity_emoji(c_rarity)
                lines.append(f"◈ [ {r_emoji} ] {c_id} {escape_html(c_name)} ×{u_cnt}")
    else:
        total_items = len(user_owned_rows)
        per_page_flat = 10
        max_page = max(1, math.ceil(total_items / per_page_flat))
        page = max(1, min(page, max_page))

        start_idx = (page - 1) * per_page_flat
        page_rows = user_owned_rows[start_idx:start_idx + per_page_flat]

        lines = [f"{owner_header} (Sorted by: {sort_by.upper()}) — Page {page}/{max_page}\n"]
        for anime, c_id, c_name, c_rarity, u_cnt in page_rows:
            r_emoji = get_rarity_emoji(c_rarity)
            lines.append(f"◈ [ {r_emoji} ] <code>#{c_id}</code> <b>{escape_html(c_name)}</b> ({escape_html(anime)}) ×{u_cnt}")

    text = "\n".join(lines)
    kb = get_harem_keyboard(user_id, page, max_page, rarity, sort_by)
    await send_or_edit_harem(message_obj, cover_photo, text, kb, is_callback)

@router.callback_query(F.data.startswith("harem_col_") | F.data.startswith("harem_amv_"))
async def cb_harem_showcase(callback: CallbackQuery, db: AsyncSession):
    parts = callback.data.split("_")
    mode = parts[1]
    user_id = int(parts[2])
    page = int(parts[3]) if len(parts) > 3 else 1

    # Ownership check — user_id is embedded directly in the callback data
    if callback.from_user.id != user_id:
        try:
            await callback.answer(f"{get_plain_emoji('warning')} This is not your showcase! Use /harem to view yours.", show_alert=True)
        except Exception:
            pass
        return

    await render_harem_showcase(user_id, mode, page, callback.message, db, is_callback=True)
    try:
        await callback.answer()
    except Exception:
        pass

async def render_harem_showcase(user_id: int, mode: str, page: int, message_obj, db: AsyncSession, is_callback: bool = True):
    u_stmt = select(User).where(User.user_id == user_id)
    u_res = await db.execute(u_stmt)
    user = u_res.scalar_one_or_none()
    owner_name = escape_html(user.first_name) if (user and user.first_name) else "Trainer"

    stmt = (
        select(Character, func.count(UserCharacter.id).label("user_count"))
        .join(UserCharacter, UserCharacter.character_id == Character.id)
        .where(UserCharacter.user_id == user_id)
        .group_by(Character.id)
        .order_by(Character.id)
    )
    res = await db.execute(stmt)
    rows = res.all()

    if not rows:
        text = f"🎒 <b>{owner_name}'s Collection is empty!</b>"
        await send_or_edit_harem(message_obj, get_cover_media(), text, get_showcase_keyboard(user_id, mode, 1, 1), is_callback)
        return

    total_items = len(rows)
    page = max(1, min(page, total_items))
    char, u_cnt = rows[page - 1]

    r_emoji = get_rarity_emoji(char.rarity)
    title_header = "💌 <b>HAREM AMV EDIT SHOWCASE</b>" if mode == "amv" else "🖼️ <b>COLLECTION SHOWCASE</b>"
    
    from utils.formatters import get_clean_name
    text = (
        f"{title_header} ({page}/{total_items})\n"
        f"{get_emoji('user')} <b>Owner:</b> <a href=\"tg://user?id={user_id}\">{owner_name}</a>\n\n"
        + format_blockquote(
            f"🌟 <b>Name:</b> {escape_html(char.name)}\n"
            f"{get_emoji('id')} <b>ID:</b> #{char.id}\n"
            f"{get_emoji('tv')} <b>Anime:</b> {escape_html(char.anime)}\n"
            f"🎬 <b>Rarity:</b> {r_emoji} {char.rarity}\n"
            f"📦 <b>Copies Owned:</b> ×{u_cnt}"
        )
    )
    media_url = char.image_url if char.image_url else DEFAULT_CHAR_PHOTO
    kb = get_showcase_keyboard(user_id, mode, page, total_items)
    await send_or_edit_harem(message_obj, media_url, text, kb, is_callback)
@router.message(Command("check", "cid", "search"))
async def cmd_check(message: Message, db: AsyncSession):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.reply(f"{get_emoji('warning')} <b>Usage:</b>\n{get_emoji('pointer')} <code>/check &lt;id&gt;</code> to view details\n{get_emoji('pointer')} <code>/search &lt;name&gt;</code> (or <code>/cid &lt;name&gt;</code>) to view variants list", parse_mode="HTML")
        return
    query_str = parts[1].strip()
    from utils.formatters import get_clean_name

    if query_str.isdigit():
        # User is checking a specific character ID -> Show details
        stmt = select(Character).where(Character.id == int(query_str))
        res = await db.execute(stmt)
        character = res.scalar_one_or_none()

        if not character:
            await message.reply(f"{get_emoji('error')} No character found with ID #{query_str}!", parse_mode="HTML")
            return

        r_emoji = get_rarity_emoji(character.rarity)

        card = (
            f"👾 <b>Character Info</b>\n\n"
            + format_blockquote(
                f"{get_emoji('id')} <b>ID:</b> {character.id}\n"
                f"{get_emoji('no_entry')} <b>Name:</b> {escape_html(character.name)}\n"
                f"🍿 <b>Anime:</b> {escape_html(character.anime)}\n"
                f"🎬 <b>Rarity:</b> {r_emoji} {character.rarity}"
            )
        )
        photo_to_send = character.image_url if character.image_url else DEFAULT_CHAR_PHOTO
        kb = get_check_character_keyboard(character.id)
        try:
            await message.reply_photo(photo_to_send, caption=card, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                await message.reply_video(photo_to_send, caption=card, parse_mode="HTML", reply_markup=kb)
            except Exception:
                await message.reply(card, parse_mode="HTML", reply_markup=kb)
    else:
        # User is checking a name -> Show all variants paginated list
        query_clean = get_clean_name(query_str)
        if not query_clean:
            query_clean = query_str
        stmt = select(Character).where(Character.name.ilike(f"%{query_clean}%"))
        res = await db.execute(stmt)
        matches = res.scalars().all()

        if not matches:
            await message.reply(f"{get_emoji('error')} No character found matching '{escape_html(query_str)}'!", parse_mode="HTML")
            return
        base_name = get_clean_name(matches[0].name)
        anime = matches[0].anime

        stmt_all = select(Character)
        res_all = await db.execute(stmt_all)
        all_chars = res_all.scalars().all()

        base_name_norm = base_name.lower().replace('&', 'and')
        base_parts = [p.strip() for p in base_name_norm.split('and') if p.strip()]

        variants = []
        for c in all_chars:
            c_clean = get_clean_name(c.name).lower().replace('&', 'and')
            c_parts = [p.strip() for p in c_clean.split('and') if p.strip()]
            
            matched = False
            if c_clean == base_name_norm or base_name_norm in c_clean:
                matched = True
            else:
                for bp in base_parts:
                    if bp in c_parts or any(bp in cp for cp in c_parts):
                        matched = True
                        break
            if matched:
                variants.append(c)

        if not variants:
            variants = matches

        variants.sort(key=lambda x: x.id)
        limit = 8
        total_variants = len(variants)
        total_pages = (total_variants + limit - 1) // limit
        if total_pages == 0:
            total_pages = 1

        page = 1
        page_variants = variants[0:limit]

        text = (
            f"🚫 <b>{escape_html(base_name)}</b>\n"
            f"├── 🎬 <i>{escape_html(anime)}</i>\n"
            f"├── 📊 Total variants: <b>{total_variants}</b> — Page {page}/{total_pages}\n\n"
        )

        for v in page_variants:
            r_emoji = get_rarity_emoji(v.rarity)
            id_str = f"{v.id:02d}" if v.id < 100 else f"{v.id}"
            name_suffix = f" ({escape_html(v.name)})" if get_clean_name(v.name).lower() != base_name.lower() else ""
            text += f"├── {r_emoji} {v.rarity}{name_suffix} | ID: {id_str}\n"
        builder = InlineKeyboardBuilder()
        buttons = []
        buttons.append(InlineKeyboardButton(text="⏹️", callback_data="noop"))
        buttons.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))
        if total_pages > 1:
            buttons.append(InlineKeyboardButton(text="Next ➡️", callback_data=f"cid_page:2:{base_name}"))
        else:
            buttons.append(InlineKeyboardButton(text="⏹️", callback_data="noop"))

        builder.row(*buttons)
        await message.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())

@router.callback_query(F.data.startswith("cid_page:"))
async def cb_cid_page(callback: CallbackQuery, db: AsyncSession):
    parts = callback.data.split(":", 2)
    page = int(parts[1])
    char_name = parts[2]

    # Clean character name match
    stmt_all = select(Character)
    res_all = await db.execute(stmt_all)
    all_chars = res_all.scalars().all()

    from utils.formatters import get_clean_name
    char_name_norm = char_name.lower().replace('&', 'and')
    base_parts = [p.strip() for p in char_name_norm.split('and') if p.strip()]

    variants = []
    for c in all_chars:
        c_clean = get_clean_name(c.name).lower().replace('&', 'and')
        c_parts = [p.strip() for p in c_clean.split('and') if p.strip()]
        
        matched = False
        if c_clean == char_name_norm or char_name_norm in c_clean:
            matched = True
        else:
            for bp in base_parts:
                if bp in c_parts or any(bp in cp for cp in c_parts):
                    matched = True
                    break
        if matched:
            variants.append(c)
    variants.sort(key=lambda x: x.id)
    if not variants:
        await callback.answer(f"{get_plain_emoji('error')} No variants found.", show_alert=True)
        return

    anime = variants[0].anime
    limit = 8
    total_variants = len(variants)
    total_pages = (total_variants + limit - 1) // limit
    if total_pages == 0:
        total_pages = 1

    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages

    start_idx = (page - 1) * limit
    end_idx = start_idx + limit
    page_variants = variants[start_idx:end_idx]

    text = (
        f"🚫 <b>{escape_html(char_name)}</b>\n"
        f"├── 🎬 <i>{escape_html(anime)}</i>\n"
        f"├── 📊 Total variants: <b>{total_variants}</b> — Page {page}/{total_pages}\n\n"
    )

    for v in page_variants:
        r_emoji = get_rarity_emoji(v.rarity)
        id_str = f"{v.id:02d}" if v.id < 100 else f"{v.id}"
        name_suffix = f" ({escape_html(v.name)})" if get_clean_name(v.name).lower() != char_name.lower() else ""
        text += f"├── {r_emoji} {v.rarity}{name_suffix} | ID: {id_str}\n"
    builder = InlineKeyboardBuilder()
    buttons = []
    
    if page > 1:
        buttons.append(InlineKeyboardButton(text="⬅️ Prev", callback_data=f"cid_page:{page-1}:{char_name}"))
    else:
        buttons.append(InlineKeyboardButton(text="⏹️", callback_data="noop"))

    buttons.append(InlineKeyboardButton(text=f"{page}/{total_pages}", callback_data="noop"))

    if page < total_pages:
        buttons.append(InlineKeyboardButton(text="Next ➡️", callback_data=f"cid_page:{page+1}:{char_name}"))
    else:
        buttons.append(InlineKeyboardButton(text="⏹️", callback_data="noop"))

    builder.row(*buttons)
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
    await callback.answer()
@router.callback_query(F.data.startswith("who_has_"))
async def cb_who_has(callback: CallbackQuery, db: AsyncSession):
    char_id = int(callback.data.split("_")[2])
    
    char_stmt = select(Character).where(Character.id == char_id)
    char_res = await db.execute(char_stmt)
    character = char_res.scalar_one_or_none()
    if not character:
        await callback.answer(f"{get_plain_emoji('error')} Character not found.", show_alert=True)
        return

    stmt = (
        select(User.first_name, User.user_id, func.count(UserCharacter.id).label("cnt"))
        .join(UserCharacter, UserCharacter.user_id == User.user_id)
        .where(UserCharacter.character_id == char_id)
        .group_by(User.user_id)
        .order_by(func.count(UserCharacter.id).desc())
        .limit(15)
    )
    res = await db.execute(stmt)
    rows = res.all()

    if not rows:
        try:
            await callback.answer(f"{get_plain_emoji('error')} Nobody owns this character yet!", show_alert=True)
        except Exception:
            pass
        return

    lines = []
    for idx, (f_name, u_id, cnt) in enumerate(rows, 1):
        lines.append(f"{idx}. {escape_html(f_name)} ×{cnt}")

    text = (
        f"🎦 <b>Who has this character :</b>\n"
        + format_blockquote("\n".join(lines))
    )

    kb = get_check_back_keyboard(char_id)
    if callback.inline_message_id:
        try:
            await callback.bot.edit_message_caption(inline_message_id=callback.inline_message_id, caption=text, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                await callback.bot.edit_message_text(inline_message_id=callback.inline_message_id, text=text, parse_mode="HTML", reply_markup=kb)
            except Exception:
                pass
    elif callback.message:
        try:
            await callback.message.edit_caption(caption=text, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
            except Exception:
                pass
    try:
        await callback.answer()
    except Exception:
        pass

@router.callback_query(F.data.startswith("check_back_"))
async def cb_check_back(callback: CallbackQuery, db: AsyncSession):
    char_id = int(callback.data.split("_")[2])
    
    char_stmt = select(Character).where(Character.id == char_id)
    char_res = await db.execute(char_stmt)
    character = char_res.scalar_one_or_none()
    if not character:
        await callback.answer(f"{get_plain_emoji('error')} Character not found.", show_alert=True)
        return

    r_emoji = get_rarity_emoji(character.rarity)
    card = (
        f"👾 <b>Character Info</b>\n\n"
        + format_blockquote(
            f"{get_emoji('id')} <b>ID:</b> {character.id}\n"
            f"{get_emoji('no_entry')} <b>Name:</b> {escape_html(character.name)}\n"
            f"🍿 <b>Anime:</b> {escape_html(character.anime)}\n"
            f"🎬 <b>Rarity:</b> {r_emoji} {character.rarity}"
        )
    )
    
    kb = get_check_character_keyboard(character.id)
    if callback.inline_message_id:
        try:
            await callback.bot.edit_message_caption(inline_message_id=callback.inline_message_id, caption=card, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                await callback.bot.edit_message_text(inline_message_id=callback.inline_message_id, text=card, parse_mode="HTML", reply_markup=kb)
            except Exception:
                pass
    elif callback.message:
        try:
            await callback.message.edit_caption(caption=card, parse_mode="HTML", reply_markup=kb)
        except Exception:
            try:
                await callback.message.edit_text(card, parse_mode="HTML", reply_markup=kb)
            except Exception:
                pass
    try:
        await callback.answer()
    except Exception:
        pass



@router.message(Command("anime"))
async def cmd_anime(message: Message, db: AsyncSession):
    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        await message.reply(f"{get_emoji('warning')} <b>Usage:</b> <code>/anime &lt;anime_name&gt;</code>\n<i>Example: /anime Wuthering Waves</i>", parse_mode="HTML")
        return
    query_str = parts[1].strip()
    await render_anime_list(query_str, 1, message, db, is_callback=False)

@router.callback_query(F.data.startswith("anime_list_"))
async def cb_anime_list(callback: CallbackQuery, db: AsyncSession):
    parts = callback.data.split("_")
    page = int(parts[-1])
    query_str = "_".join(parts[2:-1])
    await render_anime_list(query_str, page, callback.message, db, is_callback=True)
    try:
        await callback.answer()
    except Exception:
        pass

async def render_anime_list(query_str: str, page: int, message_obj, db: AsyncSession, is_callback: bool = False):
    stmt = select(Character).where(Character.anime.ilike(f"%{query_str}%")).order_by(Character.id)
    res = await db.execute(stmt)
    characters = res.scalars().all()

    if not characters:
        text = f"{get_emoji('error')} No anime shows found matching <b>{escape_html(query_str)}</b>!"
        if is_callback:
            await message_obj.edit_text(text, parse_mode="HTML")
        else:
            await message_obj.reply(text, parse_mode="HTML")
        return

    anime_title = characters[0].anime
    per_page = 8
    total_cnt = len(characters)
    max_page = math.ceil(total_cnt / per_page)
    page = max(1, min(page, max_page))

    start_idx = (page - 1) * per_page
    page_chars = characters[start_idx:start_idx + per_page]

    lines = [f"🍿 <b>{escape_html(anime_title)}</b>", f"Total characters: <b>{total_cnt}</b> — Page <b>{page}/{max_page}</b>\n"]
    for c in page_chars:
        r_emoji = get_rarity_emoji(c.rarity)
        lines.append(f"• <b>{escape_html(c.name)}</b>\n  {r_emoji} {c.rarity} | ID: {c.id}\n")

    text = "\n".join(lines)
    kb = get_list_pagination_keyboard("anime_list", query_str, page, max_page)
    if is_callback:
        await message_obj.edit_text(text, parse_mode="HTML", reply_markup=kb)
    else:
        await message_obj.reply(text, parse_mode="HTML", reply_markup=kb)

@router.message(Command("claim"))
async def cmd_claim(message: Message, db: AsyncSession):
    user_id = message.from_user.id
    
    # 1. Owner privileges: unlimited claims and claim anywhere
    is_owner_user = user_id in config.ADMIN_IDS
    
    # 2. Check chat restriction for non-owners
    if not is_owner_user:
        official_chat_id = getattr(config, "OFFICIAL_CHAT_ID", None)
        if official_chat_id and message.chat.id != official_chat_id:
            await message.reply(
                f"{get_emoji('error')} <b>Daily Free Roll Restriction</b>\n\n"
                "You can only use the <code>/claim</code> command in our <b>Official Group Chat</b>!\n"
                f"<i>(Current Chat ID: <code>{message.chat.id}</code>, Expected: <code>{official_chat_id}</code>)</i>",
                parse_mode="HTML"
            )
            return
            
    # 3. Check claim cooldown (only for non-owners)
    if not is_owner_user:
        can_claim, time_remaining = await check_claim_cooldown(db, user_id)    
        if not can_claim:
            hours = time_remaining // 3600
            minutes = (time_remaining % 3600) // 60
            text = (
                f"⏳ <b>Daily Free Roll Cooldown!</b>\n\n"
                + format_blockquote(f"You must wait <b>{hours}h {minutes}m</b> before claiming your next random free character!\n\n<i>Resets daily at 5:30 AM IST</i>")
            )
            cover = get_cover_media("start")
            try:
                await message.reply_photo(cover, caption=text, parse_mode="HTML")
            except Exception:
                try:
                    await message.reply_video(cover, caption=text, parse_mode="HTML")
                except Exception:
                    await message.reply(text, parse_mode="HTML")
            return

    # 4. Fetch characters belonging only to rarities where claim_enabled == True
    from sqlalchemy import func
    stmt = select(Character).join(
        RarityType,
        func.lower(Character.rarity) == func.lower(RarityType.name)
    ).where(RarityType.claim_enabled == True)
    res = await db.execute(stmt)
    characters = res.scalars().all()
    
    if not characters:
        await message.reply(f"{get_emoji('warning')} No characters with active claim rarities are currently available in the database.")
        return
 
    # 5. Fetch weights of active rarities from RarityType
    stmt_rarities = select(RarityType).where(RarityType.claim_enabled == True)
    res_rarities = await db.execute(stmt_rarities)
    rarity_list = res_rarities.scalars().all()
 
    # Filter out rarities that don't have any registered characters
    char_rarity_set = {c.rarity.lower() for c in characters}
    active_rarities = [r for r in rarity_list if r.name.lower() in char_rarity_set]
 
    if not active_rarities:
        await message.reply(f"{get_emoji('warning')} No characters are currently available for any active claim rarities.")
        return
 
    total_weight = sum(r.claim_weight for r in active_rarities)
    if total_weight <= 0:
        await message.reply(f"{get_emoji('warning')} Total claim probability weight is 0. Cannot claim.")
        return
 
    # Select rarity first based strictly on claim weights
    chosen_rarity = random.choices(active_rarities, weights=[r.claim_weight for r in active_rarities], k=1)[0]
    
    # Select random character of that rarity
    candidates = [c for c in characters if c.rarity.lower() == chosen_rarity.name.lower()]
    character = random.choice(candidates)
 
    user = await get_or_create_user(db, user_id, message.from_user.username, message.from_user.first_name)
    user.total_catches += 1
    
    user_char = UserCharacter(user_id=user_id, character_id=character.id, nickname=character.name)
    db.add(user_char)
    await db.commit()
    
    # Only record claim timestamp for regular users
    if not is_owner_user:
        await record_claim(db, user_id)
        
    r_emoji = get_rarity_emoji(character.rarity)
    
    # Chance percentage calculation based strictly on weights, not character count
    chance_pct = (chosen_rarity.claim_weight / total_weight) * 100
 
    card = (
        f"{get_emoji('sparkle')} <b>CONGRATS {escape_html(message.from_user.first_name.upper())}!</b>\n\n"
        + format_blockquote(
            f"📛 <b>Name:</b> {escape_html(character.name)}\n"
            f"{get_emoji('gem')} <b>Rarity:</b> {r_emoji} {character.rarity}\n"
            f"{get_emoji('energy')} <b>Chance:</b> {chance_pct:.2f}%\n"
            f"{get_emoji('tv')} <b>Anime:</b> {escape_html(character.anime)}\n"
            f"{get_emoji('id')} <b>ID:</b> #{character.id:03d}\n\n"
            f"⏳ <i>Resets daily at 5:30 AM IST</i>"
        )
    )
    
    photo_to_send = character.image_url if character.image_url else DEFAULT_CHAR_PHOTO
    try:
        await message.reply_photo(photo_to_send, caption=card, parse_mode="HTML")
    except Exception:
        try:
            await message.reply_video(photo_to_send, caption=card, parse_mode="HTML")
        except Exception:
            await message.reply(card, parse_mode="HTML")
 
@router.message(Command("claimchance", "claimchances"))
async def cmd_claimchance(message: Message, db: AsyncSession):
    from sqlalchemy import func
    
    stmt = select(Character).join(
        RarityType,
        func.lower(Character.rarity) == func.lower(RarityType.name)
    ).where(RarityType.claim_enabled == True)
    res = await db.execute(stmt)
    characters = res.scalars().all()
    
    if not characters:
        await message.reply(f"{get_emoji('warning')} No characters with active claim rarities are currently available in the database.")
        return
 
    stmt_rarities = select(RarityType).where(RarityType.claim_enabled == True)
    res_rarities = await db.execute(stmt_rarities)
    rarity_list = res_rarities.scalars().all()
    
    # Filter only rarities that actually contain characters
    char_rarity_set = {c.rarity.lower() for c in characters}
    active_rarities = [r for r in rarity_list if r.name.lower() in char_rarity_set]
 
    if not active_rarities:
        await message.reply(f"{get_emoji('warning')} No characters are currently available for any active claim rarities.")
        return
 
    total_weight = sum(r.claim_weight for r in active_rarities)
    if total_weight <= 0:
        await message.reply(f"{get_emoji('warning')} Total claim probability weight is 0. Cannot compute claim chances.")
        return
        
    lines = []
    # Sort by weight descending
    active_rarities.sort(key=lambda x: x.claim_weight, reverse=True)
 
    for r in active_rarities:
        pct = (r.claim_weight / total_weight) * 100
        r_emoji = get_rarity_emoji(r.name)
        lines.append(f"{r_emoji} <b>{r.name}</b>: <b>{pct:.2f}%</b>")
        
    text = (
        "🎲 <b>DAILY FREE CLAIM CHANCES</b>\n\n"
        + format_blockquote("\n".join(lines))
    )
    await message.reply(text, parse_mode="HTML")

@router.message(Command("leaderboard", "top"))
async def cmd_leaderboard(message: Message, db: AsyncSession):
    parts = message.text.strip().split()
    category = "coins"
    if len(parts) > 1:
        arg = parts[1].lower()
        if "catch" in arg or "snatch" in arg:
            category = "catches"
        elif "prem" in arg or "vip" in arg:
            category = "premium"
    await render_leaderboard(category, message, db, is_callback=False)

@router.callback_query(F.data.startswith("dm_leaderboard"))
async def cb_leaderboard(callback: CallbackQuery, db: AsyncSession):
    try:
        await callback.answer()
    except Exception:
        pass
    parts = callback.data.split("_")
    category_raw = parts[2].lower() if len(parts) > 2 else "coins"
    if "catch" in category_raw or "snatch" in category_raw:
        category = "catches"
    elif "prem" in category_raw or "vip" in category_raw:
        category = "premium"
    else:
        category = "coins"
    await render_leaderboard(category, callback.message, db, is_callback=True)

async def render_leaderboard(category: str, message_obj, db: AsyncSession, is_callback: bool = False):
    category = category.lower()
    medals = ["🥇", "🥈", "🥉"]
    lines = []
    
    currency_name = getattr(config, "CURRENCY_NAME", "Gold")
    currency_emoji = getattr(config, "CURRENCY_EMOJI", "🪙")

    if category == "catches":
        header = f"{get_emoji('energy')} <b>TOP SNATCHES LEADERBOARD</b> {get_emoji('energy')}"
        stmt = select(User).order_by(desc(User.total_catches)).limit(10)
        res = await db.execute(stmt)
        top_users = res.scalars().all()
        for idx, u in enumerate(top_users):
            icon = medals[idx] if idx < 3 else f"<b>#{idx+1}</b>"
            name_str = f"@{u.username}" if u.username else u.first_name
            lines.append(f"{icon} <b>{escape_html(name_str)}</b> — <code>{u.total_catches:,} catches</code>")
        
    elif category == "premium":
        header = f"{get_emoji('crown')} <b>PREMIUM MEMBERS LEADERBOARD</b> {get_emoji('crown')}"
        now = datetime.datetime.utcnow()
        stmt = select(User).where(User.premium_until > now).order_by(User.premium_until).limit(10)
        res = await db.execute(stmt)
        top_users = res.scalars().all()
        for idx, u in enumerate(top_users):
            icon = medals[idx] if idx < 3 else f"<b>#{idx+1}</b>"
            name_str = f"@{u.username}" if u.username else u.first_name
            delta = u.premium_until - now
            tag_str = f" [{escape_html(u.premium_tag)}]" if u.premium_tag else ""
            lines.append(f"{icon} <b>{escape_html(name_str)}</b>{tag_str} — <code>{delta.days}d left</code>")
        
    else:
        category = "coins"
        header = f"{currency_emoji} <b>RICH LEADERBOARD</b> {currency_emoji}"
        stmt = select(User).order_by(desc(User.coins)).limit(10)
        res = await db.execute(stmt)
        top_users = res.scalars().all()
        for idx, u in enumerate(top_users):
            icon = medals[idx] if idx < 3 else f"<b>#{idx+1}</b>"
            name_str = f"@{u.username}" if u.username else u.first_name
            lines.append(f"{icon} <b>{escape_html(name_str)}</b> — <code>{format_coins(u.coins)} {currency_name}</code>")

    body_content = "\n".join(lines) if lines else "No players ranked yet!"
    
    text = (
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        + format_blockquote(body_content) + "\n\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )
    safe_caption = make_safe_caption(text)
    cover_media = get_cover_media("leaderboard")
    kb = get_leaderboard_keyboard(category)
    if is_callback:
        # First priority: If message already has media (photo/video/animation/caption), edit caption and keyboard directly
        has_media = bool(
            getattr(message_obj, "photo", None)
            or getattr(message_obj, "video", None)
            or getattr(message_obj, "animation", None)
            or getattr(message_obj, "caption", None)
        )
        if has_media:
            try:
                await message_obj.edit_caption(caption=safe_caption, reply_markup=kb, parse_mode="HTML")
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():
                    return
            except Exception:
                pass

        # Second priority: If message is plain text, edit text directly
        if getattr(message_obj, "text", None):
            try:
                await message_obj.edit_text(text, parse_mode="HTML", reply_markup=kb)
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():
                    return
            except Exception:
                pass

        # Fallback 1: try edit_caption
        try:
            await message_obj.edit_caption(caption=safe_caption, reply_markup=kb, parse_mode="HTML")
            return
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                return
        except Exception:
            pass

        # Fallback 2: try edit_text
        try:
            await message_obj.edit_text(text, parse_mode="HTML", reply_markup=kb)
            return
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                return
        except Exception:
            pass

        # Fallback 3: edit_media across Photo, Video, Animation
        if cover_media:
            for media_cls in (InputMediaPhoto, InputMediaVideo, InputMediaAnimation):
                try:
                    await message_obj.edit_media(media_cls(media=cover_media, caption=safe_caption, parse_mode="HTML"), reply_markup=kb)
                    return
                except TelegramBadRequest as e:
                    if "not modified" in str(e).lower():
                        return
                except Exception:
                    continue
    else:
        if cover_media:
            try:
                await message_obj.reply_photo(cover_media, caption=safe_caption, parse_mode="HTML", reply_markup=kb)
                return
            except Exception:
                try:
                    await message_obj.reply_video(cover_media, caption=safe_caption, parse_mode="HTML", reply_markup=kb)
                    return
                except Exception:
                    try:
                        await message_obj.reply_animation(cover_media, caption=safe_caption, parse_mode="HTML", reply_markup=kb)
                        return
                    except Exception:
                        pass
        await message_obj.reply(text, parse_mode="HTML", reply_markup=kb)

@router.message(Command("settheme"))
async def cmd_settheme(message: Message, db: AsyncSession):
    user = await get_or_create_user(db, message.from_user.id, message.from_user.username, message.from_user.first_name)
    unlocked = [t.strip().lower() for t in (user.unlocked_themes or "default").split(",") if t.strip()]

    theme_details = {
        "default": {"name": "Default Theme", "emoji": f"{get_emoji('trophy')}"},
        "sakura": {"name": "Sakura Theme", "emoji": "🌸"},
        "cosmic": {"name": "Cosmic Theme", "emoji": "🌌"},
        "gold": {"name": "Gold VIP Theme", "emoji": f"{get_emoji('crown')}"},
        "dark": {"name": "Dark Knight Theme", "emoji": "🦇"},
        "cyber": {"name": "Neon Cyber Theme", "emoji": "👾"},
        "phoenix": {"name": "Phoenix Theme", "emoji": "🐦‍🔥"}
    }

    text = (
        "🎨 <b>Choose Your Trainer Profile Theme</b>\n\n"
        + format_blockquote(
            "Select one of your unlocked profile card themes below to apply it dynamically to your profile card!\n\n"
            f"{get_emoji('sparkle')} <b>Active Theme:</b> {theme_details.get(user.selected_theme or 'default', theme_details['default'])['name']}"
        )
    )

    builder = InlineKeyboardBuilder()
    for key, info in theme_details.items():
        if key in unlocked:
            is_active = (user.selected_theme or "default").lower() == key
            label = f"{info['emoji']} {info['name']}" + (" (Active)" if is_active else "")
            builder.row(InlineKeyboardButton(text=label, callback_data=f"set_theme_{key}"))
        else:
            label = f"🔒 {info['name']} (Lock)"
            builder.row(InlineKeyboardButton(text=label, callback_data="noop"))
    builder.row(
        InlineKeyboardButton(text=f"{get_emoji('back')} Back to Profile", callback_data="dm_profile"),
        InlineKeyboardButton(text="🏠 Hub", callback_data="dm_home")
    )

    await message.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())

@router.callback_query(F.data.startswith("cb_themes_menu"))
async def cb_themes_menu(callback: CallbackQuery, db: AsyncSession):
    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    unlocked = [t.strip().lower() for t in (user.unlocked_themes or "default").split(",") if t.strip()]

    theme_details = {
        "default": {"name": "Default Theme", "emoji": f"{get_emoji('trophy')}"},
        "sakura": {"name": "Sakura Theme", "emoji": "🌸"},
        "cosmic": {"name": "Cosmic Theme", "emoji": "🌌"},
        "gold": {"name": "Gold VIP Theme", "emoji": f"{get_emoji('crown')}"},
        "dark": {"name": "Dark Knight Theme", "emoji": "🦇"},
        "cyber": {"name": "Neon Cyber Theme", "emoji": "👾"},
        "phoenix": {"name": "Phoenix Theme", "emoji": "🐦‍🔥"}
    }

    text = (
        "🎨 <b>Choose Your Trainer Profile Theme</b>\n\n"
        + format_blockquote(
            "Select one of your unlocked profile card themes below to apply it dynamically to your profile card!\n\n"
            f"{get_emoji('sparkle')} <b>Active Theme:</b> {theme_details.get(user.selected_theme or 'default', theme_details['default'])['name']}"
        )
    )

    builder = InlineKeyboardBuilder()
    for key, info in theme_details.items():
        if key in unlocked:
            is_active = (user.selected_theme or "default").lower() == key
            label = f"{info['emoji']} {info['name']}" + (" (Active)" if is_active else "")
            builder.row(InlineKeyboardButton(text=label, callback_data=f"set_theme_{key}"))
        else:
            label = f"🔒 {info['name']} (Lock)"
            builder.row(InlineKeyboardButton(text=label, callback_data="noop"))
    builder.row(
        InlineKeyboardButton(text=f"{get_emoji('back')} Back to Profile", callback_data="dm_profile"),
        InlineKeyboardButton(text="🏠 Hub", callback_data="dm_home")
    )

    cover_media = await get_user_harem_cover(user, db)
    await send_or_edit_harem(callback.message, cover_media, text, builder.as_markup(), is_callback=True)
    await callback.answer()

@router.callback_query(F.data.startswith("set_theme_"))
async def cb_set_theme(callback: CallbackQuery, db: AsyncSession):
    theme_key = callback.data.replace("set_theme_", "")
    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    unlocked = [t.strip().lower() for t in (user.unlocked_themes or "default").split(",") if t.strip()]

    if theme_key not in unlocked:
        await callback.answer(f"{get_plain_emoji('error')} You haven't unlocked this theme yet!", show_alert=True)
        return

    user.selected_theme = theme_key
    await db.commit()

    await callback.answer(f"{get_plain_emoji('success')} Applied theme successfully!", show_alert=True)
    
    theme_details = {
        "default": {"name": "Default Theme", "emoji": f"{get_emoji('trophy')}"},
        "sakura": {"name": "Sakura Theme", "emoji": "🌸"},
        "cosmic": {"name": "Cosmic Theme", "emoji": "🌌"},
        "gold": {"name": "Gold VIP Theme", "emoji": f"{get_emoji('crown')}"},
        "dark": {"name": "Dark Knight Theme", "emoji": "🦇"},
        "cyber": {"name": "Neon Cyber Theme", "emoji": "👾"},
        "phoenix": {"name": "Phoenix Theme", "emoji": "🐦‍🔥"}
    }
    text = (
        "🎨 <b>Choose Your Trainer Profile Theme</b>\n\n"
        + format_blockquote(
            "Select one of your unlocked profile card themes below to apply it dynamically to your profile card!\n\n"
            f"{get_emoji('sparkle')} <b>Active Theme:</b> {theme_details.get(user.selected_theme or 'default', theme_details['default'])['name']}"
        )
    )

    builder = InlineKeyboardBuilder()
    for key, info in theme_details.items():
        if key in unlocked:
            is_active = (user.selected_theme or "default").lower() == key
            label = f"{info['emoji']} {info['name']}" + (" (Active)" if is_active else "")
            builder.row(InlineKeyboardButton(text=label, callback_data=f"set_theme_{key}"))
        else:
            label = f"🔒 {info['name']} (Lock)"
            builder.row(InlineKeyboardButton(text=label, callback_data="noop"))
    builder.row(
        InlineKeyboardButton(text=f"{get_emoji('back')} Back to Profile", callback_data="dm_profile"),
        InlineKeyboardButton(text="🏠 Hub", callback_data="dm_home")
    )

    cover_media = await get_user_harem_cover(user, db)
    await send_or_edit_harem(callback.message, cover_media, text, builder.as_markup(), is_callback=True)

# --- COINS AND CHARACTER TRANSFER COMMANDS ---

@router.message(Command("pay"))
async def cmd_pay(message: Message, db: AsyncSession):
    parts = message.text.strip().split()
    
    target_user_id = None
    target_name = None
    amount = 0
    
    if message.reply_to_message and message.reply_to_message.from_user:
        if len(parts) < 2:
            await message.reply(f"{get_emoji('warning')} <b>Usage:</b> Reply to someone with <code>/pay &lt;amount&gt;</code>", parse_mode="HTML")
            return
        amount_str = parts[1]
        if not amount_str.isdigit():
            await message.reply(f"{get_emoji('error')} Amount must be a valid positive number.")
            return
        amount = int(amount_str)
        target_user_id = message.reply_to_message.from_user.id
        target_name = message.reply_to_message.from_user.first_name
    else:
        if len(parts) < 3:
            await message.reply(f"{get_emoji('warning')} <b>Usage:</b> <code>/pay &lt;@username or user_id&gt; &lt;amount&gt;</code>", parse_mode="HTML")
            return
        target_str = parts[1].strip()
        amount_str = parts[2].strip()
        if not amount_str.isdigit():
            await message.reply(f"{get_emoji('error')} Amount must be a valid positive number.")
            return
        amount = int(amount_str)
        
        if target_str.isdigit():
            target_user_id = int(target_str)
        elif target_str.startswith("@"):
            username = target_str[1:]
            stmt = select(User).where(User.username.ilike(username))
            res = await db.execute(stmt)
            target_user = res.scalar_one_or_none()
            if target_user:
                target_user_id = target_user.user_id
                target_name = target_user.first_name
            else:
                await message.reply(f"{get_emoji('error')} Trainer with username <b>{target_str}</b> not found in bot database.", parse_mode="HTML")
                return
        else:
            await message.reply(f"{get_emoji('error')} Please provide a valid <code>@username</code> or numerical <code>user_id</code>.", parse_mode="HTML")
            return

    if amount <= 0:
        await message.reply(f"{get_emoji('error')} Amount must be greater than 0.")
        return

    sender_id = message.from_user.id
    if sender_id == target_user_id:
        await message.reply(f"{get_emoji('error')} You cannot pay yourself!")
        return

    sender = await get_or_create_user(db, sender_id, message.from_user.username, message.from_user.first_name)
    if sender.coins < amount:
        await message.reply(f"{get_emoji('error')} You do not have enough coins! Your balance: <b>{sender.coins:,}</b> Coins.", parse_mode="HTML")
        return

    target = None
    if target_user_id:
        stmt = select(User).where(User.user_id == target_user_id)
        res = await db.execute(stmt)
        target = res.scalar_one_or_none()

    if not target:
        await message.reply(f"{get_emoji('error')} Target trainer not found in bot database.")
        return

    sender.coins -= amount
    target.coins += amount
    await db.commit()

    from utils.dm_notify import send_gold_dm
    await send_gold_dm(message.bot, target.user_id, amount, target.coins, sender_name=message.from_user.first_name or "Trainer")

    sender_name = escape_html(message.from_user.first_name)
    target_first_name = escape_html(target.first_name)
    
    text = (
        "💸 <b>COIN TRANSFER SUCCESSFUL!</b>\n\n"
        + format_blockquote(
            f"{get_emoji('user')} <b>Sender:</b> {sender_name}\n"
            f"{get_emoji('user')} <b>Recipient:</b> {target_first_name}\n"
            f"{get_emoji('coin')} <b>Amount:</b> {amount:,} Coins\n\n"
            f"💳 <b>Your New Balance:</b> {sender.coins:,} Coins"
        )
    )
    await message.reply(text, parse_mode="HTML")

@router.message(Command("chk", "balance"))
async def cmd_balance(message: Message, db: AsyncSession):
    target_user_id = message.from_user.id
    is_self = True
    
    if message.reply_to_message:
        target_user_id = message.reply_to_message.from_user.id
        is_self = False
    else:
        parts = message.text.strip().split()
        if len(parts) > 1:
            target_str = parts[1].strip()
            if target_str.isdigit():
                target_user_id = int(target_str)
                is_self = (target_user_id == message.from_user.id)
            elif target_str.startswith("@"):
                username = target_str[1:]
                stmt = select(User).where(User.username.ilike(username))
                res = await db.execute(stmt)
                user_obj = res.scalar_one_or_none()
                if user_obj:
                    target_user_id = user_obj.user_id
                    is_self = (target_user_id == message.from_user.id)
                else:
                    await message.reply(f"{get_emoji('error')} Trainer <b>{target_str}</b> not found.", parse_mode="HTML")
                    return

    user = await get_or_create_user(db, target_user_id, None, None)
    if not user:
        await message.reply(f"{get_emoji('error')} Trainer not found in database.")
        return

    name = "Your" if is_self else f"<b>{escape_html(user.first_name)}</b>'s"
    text = (
        f"💳 <b>BALANCE INQUIRY</b>\n\n"
        + format_blockquote(
            f"{get_emoji('user')} <b>Trainer:</b> {escape_html(user.first_name)}\n"
            f"{get_emoji('coin')} <b>Coins:</b> {user.coins:,} Coins\n"
            f"{get_emoji('trophy')} <b>Total Catches:</b> {user.total_catches:,} characters"
        )
    )
    await message.reply(text, parse_mode="HTML")

@router.message(Command("gift"))
async def cmd_gift(message: Message, db: AsyncSession):
    parts = message.text.strip().split()
    
    target_user_id = None
    char_id = None
    
    if message.reply_to_message and message.reply_to_message.from_user:
        if len(parts) < 2:
            await message.reply(f"{get_emoji('warning')} <b>Usage:</b> Reply to someone with <code>/gift &lt;character_id&gt;</code>", parse_mode="HTML")
            return
        char_str = parts[1]
        if not char_str.isdigit():
            await message.reply(f"{get_emoji('error')} Character ID must be a number.")
            return
        char_id = int(char_str)
        target_user_id = message.reply_to_message.from_user.id
    else:
        if len(parts) < 3:
            await message.reply(f"{get_emoji('warning')} <b>Usage:</b> <code>/gift &lt;@username or user_id&gt; &lt;character_id&gt;</code>", parse_mode="HTML")
            return
        target_str = parts[1].strip()
        char_str = parts[2].strip()
        if not char_str.isdigit():
            await message.reply(f"{get_emoji('error')} Character ID must be a number.")
            return
        char_id = int(char_str)
        
        if target_str.isdigit():
            target_user_id = int(target_str)
        elif target_str.startswith("@"):
            username = target_str[1:]
            stmt = select(User).where(User.username.ilike(username))
            res = await db.execute(stmt)
            target_user = res.scalar_one_or_none()
            if target_user:
                target_user_id = target_user.user_id
            else:
                await message.reply(f"{get_emoji('error')} Trainer with username <b>{target_str}</b> not found.", parse_mode="HTML")
                return
        else:
            await message.reply(f"{get_emoji('error')} Please provide a valid <code>@username</code> or numerical <code>user_id</code>.", parse_mode="HTML")
            return

    sender_id = message.from_user.id
    if sender_id == target_user_id:
        await message.reply(f"{get_emoji('error')} You cannot gift a character to yourself!")
        return

    char_stmt = select(Character).where(Character.id == char_id)
    char_res = await db.execute(char_stmt)
    character = char_res.scalar_one_or_none()
    if not character:
        await message.reply(f"{get_emoji('error')} Character ID #{char_id} not found in database.")
        return

    uc_stmt = select(UserCharacter).where(UserCharacter.user_id == sender_id, UserCharacter.character_id == char_id).limit(1)
    uc_res = await db.execute(uc_stmt)
    sender_uc = uc_res.scalar_one_or_none()
    
    if not sender_uc:
        await message.reply(f"{get_emoji('error')} You do not own character <b>{escape_html(character.name)}</b>!", parse_mode="HTML")
        return

    target_user = await get_or_create_user(db, target_user_id, None, None)
    if not target_user:
        await message.reply(f"{get_emoji('error')} Target trainer not found.")
        return

    sender_uc.user_id = target_user_id
    sender = await db.get(User, sender_id)
    if sender and sender.favorite_character_id == char_id:
        rem = (await db.execute(
            select(func.count(UserCharacter.id)).where(
                UserCharacter.user_id == sender_id,
                UserCharacter.character_id == char_id,
                UserCharacter.id != sender_uc.id
            )
        )).scalar() or 0
        if rem == 0:
            sender.favorite_character_id = None
    await db.commit()

    from utils.dm_notify import send_character_dm
    await send_character_dm(message.bot, target_user_id, character, sender_name=message.from_user.first_name or "Trainer")

    r_emoji = get_rarity_emoji(character.rarity)
    sender_name = escape_html(message.from_user.first_name)
    target_name = escape_html(target_user.first_name)
    
    text = (
        f"{get_emoji('gift')} <b>CHARACTER GIFTED SUCCESSFUL!</b>\n\n"
        + format_blockquote(
            f"{get_emoji('user')} <b>From:</b> {sender_name}\n"
            f"{get_emoji('user')} <b>To:</b> {target_name}\n\n"
            f"👾 <b>Character:</b> {escape_html(character.name)}\n"
            f"{get_emoji('gem')} <b>Rarity:</b> {r_emoji} {character.rarity}\n"
            f"{get_emoji('id')} <b>ID:</b> #{character.id}"
        )
    )
    
    photo = character.image_url if character.image_url else DEFAULT_CHAR_PHOTO
    try:
        await message.reply_photo(photo, caption=text, parse_mode="HTML")
    except Exception:
        try:
            await message.reply_video(photo, caption=text, parse_mode="HTML")
        except Exception:
            await message.reply(text, parse_mode="HTML")


@router.message(Command("vipclaim", ignore_mention=True))
async def cmd_vipclaim(message: Message, db: AsyncSession):
    user_id = message.from_user.id
    now = datetime.datetime.utcnow()
    
    # 1. Check VIP / Owner status
    is_owner_user = user_id in config.ADMIN_IDS
    
    user = await get_or_create_user(db, user_id, message.from_user.username, message.from_user.first_name)
    is_vip = (user.premium_until and user.premium_until > now) or is_owner_user
    
    if not is_vip:
        await message.reply(
            f"👑 <b>AniVerse VIP Exclusive!</b>\n\n"
            + format_blockquote(
                "<b>/vipclaim</b> is reserved exclusively for <b>VIP Pass</b> holders!\n\n"
                "✨ <b>Exclusive VIP Claim Pool (50/50 Chance):</b>\n"
                "• 📹 <b>Amv</b> (50% Chance)\n"
                "• 💎 <b>Expensive</b> (50% Chance)\n"
                "• 🪙 <b>Bonus:</b> Up to +2,500 Gold every claim!\n\n"
                "<i>Upgrade to VIP or contact bot admins to get your VIP Pass!</i>"
            ),
            parse_mode="HTML"
        )
        return

    # 2. Check VIP Claim cooldown (owners bypass cooldown)
    if not is_owner_user:
        can_claim, time_remaining = await check_vip_claim_cooldown(db, user_id)
        if not can_claim:
            hours = time_remaining // 3600
            minutes = (time_remaining % 3600) // 60
            text = (
                f"⏳ <b>VIP Claim Cooldown!</b>\n\n"
                + format_blockquote(
                    f"You have already summoned your VIP character today!\n\n"
                    f"⏳ Next VIP Claim available in: <b>{hours}h {minutes}m</b>\n"
                    f"<i>Resets daily at 5:30 AM IST</i>"
                )
            )
            cover = get_cover_media("start")
            try:
                await message.reply_photo(cover, caption=text, parse_mode="HTML")
            except Exception:
                try:
                    await message.reply_video(cover, caption=text, parse_mode="HTML")
                except Exception:
                    await message.reply(text, parse_mode="HTML")
            return

    # 3. Fetch ONLY Amv and Expensive characters
    from sqlalchemy import func
    stmt = select(Character).where(
        func.lower(Character.rarity).in_(["amv", "expensive"])
    )
    res = await db.execute(stmt)
    characters = res.scalars().all()

    if not characters:
        await message.reply(
            f"{get_emoji('warning')} No <b>Amv</b> or <b>Expensive</b> characters found in database yet.\n"
            f"Please add characters with rarity <code>Amv</code> or <code>Expensive</code> using <code>/addchar</code>.",
            parse_mode="HTML"
        )
        return

    # 4. Strict 50 / 50 Chance Split
    rarity_weights = {"amv": 50, "expensive": 50}
    
    # Group characters by lowercase rarity
    rarity_buckets = {}
    for c in characters:
        r_key = c.rarity.lower()
        rarity_buckets.setdefault(r_key, []).append(c)

    available_buckets = [r for r in rarity_weights.keys() if r in rarity_buckets]
    chosen_bucket = random.choices(
        available_buckets,
        weights=[rarity_weights[r] for r in available_buckets],
        k=1
    )[0]
    
    character = random.choice(rarity_buckets[chosen_bucket])

    # 5. Grant VIP bonus coins (1,000 to 2,500 Gold)
    bonus_coins = random.randint(1000, 2500)
    user.coins += bonus_coins
    user.total_catches += 1

    # Add to user harem
    user_char = UserCharacter(user_id=user_id, character_id=character.id, nickname=character.name)
    db.add(user_char)
    await db.commit()

    if not is_owner_user:
        await record_vip_claim(db, user_id)

    r_emoji = get_rarity_emoji(character.rarity)
    
    card = (
        f"👑 <b>VIP SUMMON SUCCESSFUL!</b> 👑\n\n"
        + format_blockquote(
            f"📛 <b>Name:</b> {escape_html(character.name)}\n"
            f"{get_emoji('gem')} <b>Rarity:</b> {r_emoji} {character.rarity}\n"
            f"{get_emoji('tv')} <b>Anime:</b> {escape_html(character.anime)}\n"
            f"{get_emoji('id')} <b>Character ID:</b> #{character.id:03d}\n"
            f"{get_emoji('coin')} <b>VIP Bonus:</b> +{bonus_coins:,} Gold!\n"
            f"🪙 <b>New Balance:</b> {user.coins:,} Gold\n\n"
            f"<i>Next VIP claim resets daily at 5:30 AM IST</i>"
        )
    )

    photo_to_send = character.image_url if character.image_url else DEFAULT_CHAR_PHOTO
    try:
        await message.reply_video(photo_to_send, caption=card, parse_mode="HTML")
    except Exception:
        try:
            await message.reply_photo(photo_to_send, caption=card, parse_mode="HTML")
        except Exception:
            await message.reply(card, parse_mode="HTML")


@router.message(Command("vipplan", "vip", "premiumplan", ignore_mention=True))
async def cmd_vipplan(message: Message, db: AsyncSession):
    """View AniVerse VIP / Premium Plan perks, pricing, and personal status."""
    user_id = message.from_user.id
    now = datetime.datetime.utcnow()
    
    is_owner_user = user_id in config.ADMIN_IDS
    user = await get_or_create_user(db, user_id, message.from_user.username, message.from_user.first_name)
    
    is_vip = (user.premium_until and user.premium_until > now) or is_owner_user
    
    if user_id in getattr(config, "DEVELOPER_IDS", []):
        status_line = "🛠️ <b>Status:</b> <code>LIFETIME DEVELOPER VIP</code>"
    elif user_id in getattr(config, "OWNER_IDS", config.ADMIN_IDS[:1]):
        status_line = "👑 <b>Status:</b> <code>LIFETIME OWNER VIP</code>"
    elif user_id in getattr(config, "COOWNER_IDS", []):
        status_line = "👑 <b>Status:</b> <code>LIFETIME CO-OWNER VIP</code>"
    elif is_vip:
        delta = user.premium_until - now
        days = delta.days
        hours = delta.seconds // 3600
        mins = (delta.seconds % 3600) // 60
        status_line = f"👑 <b>Status:</b> <code>ACTIVE VIP</code> ({days}d {hours}h {mins}m left)"
    else:
        status_line = "⚪ <b>Status:</b> <code>FREE TRAINER</code>"

    text = (
        f"👑 <b>ANIVERSE VIP PASS</b> 👑\n\n"
        f"{status_line}\n\n"
        + format_blockquote(
            "🌟 <b>VIP EXCLUSIVE PERKS:</b>\n"
            "• 🎬 <b>Daily /vipclaim:</b> Guaranteed <b>Amv</b> or <b>Expensive</b> character drop (50/50 chance)!\n"
            "• 👑 <b>Exclusive /vipshop:</b> Daily 5 AM rotating shop with rare &amp; limited characters\n"
            "• 🪙 <b>2× Catch Coins:</b> Double Gold earned from catching & guessing characters\n"
            "• 💡 <b>Free Spawn Hints:</b> Reveal complete character names for free on wild spawns\n"
            "• 🪙 <b>Daily Bonus Gold:</b> +1,000 to +2,500 Gold every /vipclaim\n"
            "• 👑 <b>VIP Trainer Badge:</b> Displayed on your profile card & rank\n"
            "• 🎒 <b>Double Daily Claims:</b> Claim both /claim AND /vipclaim daily\n"
            "• 🥷 <b>VIP Steal (/rob &amp; /steal):</b> 100% Success Rate + 100% Loot Boost (2×)\n"
            "• 🛡️ <b>Rob Defense Boost:</b> Increased defense against thief players\n\n"
            "💎 <b>VIP MEMBERSHIP PLANS:</b>\n"
            "• 🥉 <b>Weekly (7 Days):</b> ₹39\n"
            "• 🥈 <b>Monthly (30 Days):</b> ₹79\n"
            "• 🥇 <b>2 Months (60 Days):</b> ₹129\n"
            "• 👑 <b>3 Months (90 Days):</b> ₹199\n\n"
            "📩 <b>How to Activate VIP:</b>\n"
            "Contact our bot support/owner to activate your pass, or use an official VIP gift code!"
        )
    )

    cover = get_cover_media("start")
    try:
        await message.reply_photo(cover, caption=text, parse_mode="HTML")
    except Exception:
        try:
            await message.reply_video(cover, caption=text, parse_mode="HTML")
        except Exception:
            await message.reply(text, parse_mode="HTML")


ACHIEVEMENTS = [
    (100, "🥉 First Snatch"),
    (200, "🥈 Rising Otaku"),
    (350, "🥇 Waifu Collector"),
    (500, "💎 Elite Summoner"),
    (1000, "🏆 Harem Champion"),
    (5000, "🌟 Anime Legend"),
    (10000, "👑 Grand Senpai"),
    (25000, "🔮 Mythic Overlord"),
]


def get_milestone_unlock_banner(total_catches: int) -> str:
    """Return an achievement unlock banner if total_catches hits an exact milestone, else ''."""
    for req, title in ACHIEVEMENTS:
        if total_catches == req:
            return (
                "\n\n"
                + format_blockquote(
                    f"🏆 <b>ACHIEVEMENT UNLOCKED!</b>\n"
                    f"✨ <b>{title}</b> — <code>{req:,} catches</code> 🎉"
                )
            )
    return ""


async def build_achievements_card(user: User, db: AsyncSession) -> str:
    """Build a styled achievements card for the given user."""
    total_catches = (
        await db.execute(
            select(func.count(UserCharacter.id)).where(UserCharacter.user_id == user.user_id)
        )
    ).scalar() or 0

    unlocked_count = sum(1 for req, _ in ACHIEVEMENTS if total_catches >= req)
    overall_pct = int((unlocked_count / len(ACHIEVEMENTS)) * 100)
    overall_filled = min(8, max(0, unlocked_count))
    overall_bar = "▰" * overall_filled + "▱" * (8 - overall_filled)

    lines = []
    next_goal = None
    for req, title in ACHIEVEMENTS:
        if total_catches >= req:
            lines.append(f"✅ <b>{title}</b> • <code>{req:,}</code>")
        else:
            if next_goal is None:
                next_goal = (req, title)
            filled = min(8, max(0, int((total_catches / req) * 8)))
            bar = "█" * filled + "░" * (8 - filled)
            lines.append(f"🔒 <b>{title}</b>\n    ╰ <code>[{bar}]</code> <code>{total_catches:,}/{req:,}</code>")

    if next_goal:
        req, title = next_goal
        remaining = req - total_catches
        footer = f"🎯 <b>Next:</b> {title} (<code>{remaining:,}</code> left)"
    else:
        footer = "👑 <b>ALL MILESTONES COMPLETED!</b>"

    trainer_name = escape_html(user.first_name or "Trainer")
    return (
        f"╭───「 {get_emoji('trophy')} <b>ACHIEVEMENTS</b> 」───╮\n"
        f"👤 <a href=\"tg://user?id={user.user_id}\">{trainer_name}</a>\n"
        f"🎖️ <b>Unlocked:</b> <code>{unlocked_count}/{len(ACHIEVEMENTS)}</code>  |  "
        f"{get_emoji('energy')} <b>Catches:</b> <code>{total_catches:,}</code>\n"
        f"📊 <code>{overall_bar}</code> <b>{overall_pct}%</b>\n\n"
        + format_blockquote("\n".join(lines))
        + f"\n\n{footer}"
    )


@router.message(Command("achievements", "achievement"))
async def cmd_achievements(message: Message, db: AsyncSession):
    """Display catch-count milestone achievements and progress bars."""
    user = await get_or_create_user(
        db,
        message.from_user.id,
        message.from_user.username if message.from_user else "",
        message.from_user.first_name if message.from_user else "Trainer",
    )
    text = await build_achievements_card(user, db)
    cover_photo = await get_user_harem_cover(user, db)
    is_group = message.chat.type != "private"
    kb = get_achievements_keyboard(user.user_id, is_group=is_group)
    await send_or_edit_harem(message, cover_photo, text, kb, is_callback=False)


@router.callback_query(F.data.startswith("achievements_view"))
async def cb_achievements(callback: CallbackQuery, db: AsyncSession):
    """Show achievements card via inline button callback."""
    parts = callback.data.split("_")
    target_id = callback.from_user.id
    if len(parts) >= 3 and parts[2].isdigit():
        requested_id = int(parts[2])
        is_owner = callback.from_user and callback.from_user.id in config.ADMIN_IDS
        if requested_id == callback.from_user.id or is_owner:
            target_id = requested_id

    user = await get_or_create_user(
        db,
        target_id,
        callback.from_user.username if target_id == callback.from_user.id else "",
        callback.from_user.first_name if target_id == callback.from_user.id else "Trainer",
    )
    text = await build_achievements_card(user, db)
    cover_photo = await get_user_harem_cover(user, db)
    is_group = callback.message.chat.type != "private"
    kb = get_achievements_keyboard(user.user_id, is_group=is_group)
    await send_or_edit_harem(callback.message, cover_photo, text, kb, is_callback=True)
    try:
        await callback.answer()
    except Exception:
        pass
