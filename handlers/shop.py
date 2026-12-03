from utils.emojis import get_emoji, get_plain_emoji
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InputMediaPhoto, InputMediaVideo, InputMediaAnimation
from aiogram.exceptions import TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardButton
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import config
from database.models import User, Character, UserCharacter
from utils.formatters import format_blockquote, get_rarity_emoji, escape_html
from keyboards.inline import get_back_to_hub_keyboard
from handlers.start import get_or_create_user
from utils.settings import get_cover_media

router = Router()

ROB_SHIELD_PRICE = 1000

THEMES = {
    "sakura": {"name": "Sakura Theme", "price": 50000, "emoji": "🌸", "description": "Beautiful pink sakura blossoms and pink frame accents."},
    "cosmic": {"name": "Cosmic Theme", "price": 75000, "emoji": "🌌", "description": "Starry space aesthetics with celestial frame accents."},
    "gold": {"name": "Gold VIP Theme", "price": 100000, "emoji": f"{get_emoji('crown')}", "description": "Shining gold crown borders and golden frame accents."},
    "dark": {"name": "Dark Knight Theme", "price": 120000, "emoji": "🦇", "description": "Dark gothic aesthetic with bat accents and black frame."},
    "cyber": {"name": "Neon Cyber Theme", "price": 150000, "emoji": "👾", "description": "Vibrant neon cyan and purple futuristic grid design."},
    "phoenix": {"name": "Phoenix Theme", "price": 200000, "emoji": "🐦‍🔥", "description": "Blazing fire crimson borders and phoenix emblem accents."},
    "frost": {"name": "Frostbite Theme", "price": 75000, "emoji": "❄️", "description": "Limited Winter Event icy blue crystal frame accents."},
    "festive": {"name": "Winter Wonderland Theme", "price": 100000, "emoji": "🎄", "description": "Limited Winter Event festive holiday frame accents."},
    "aurora": {"name": "Aurora Borealis Theme", "price": 150000, "emoji": "🌌", "description": "Limited Winter Event northern lights frame accents."}
}

async def send_or_edit_shop(message_obj, cover_media: str, text: str, reply_markup, is_callback: bool, prefer_edit_media: bool = False):
    import logging
    _log = logging.getLogger(__name__)
    cover_media = cover_media.strip() if isinstance(cover_media, str) else cover_media

    if is_callback:
        if prefer_edit_media and cover_media:
            for media_cls in (InputMediaPhoto, InputMediaVideo, InputMediaAnimation):
                try:
                    await message_obj.edit_media(media_cls(media=cover_media, caption=text, parse_mode="HTML"), reply_markup=reply_markup)
                    return
                except TelegramBadRequest as e:
                    if "not modified" in str(e).lower():
                        return
                    _log.debug(f"VIP shop edit_media ({media_cls.__name__}) failed: {e}")
                except Exception as e:
                    _log.debug(f"VIP shop edit_media ({media_cls.__name__}) error: {e}")
                    continue

            # If edit_media couldn't switch media (e.g. text->media or incompatible media type),
            # send a fresh media message attached to the original command so the new photo/video always shows!
            reply_target = getattr(message_obj, "reply_to_message", None) or message_obj
            sent = False
            for send_fn in (reply_target.reply_photo, reply_target.reply_video, reply_target.reply_animation):
                try:
                    await send_fn(cover_media, caption=text, parse_mode="HTML", reply_markup=reply_markup)
                    sent = True
                    break
                except Exception:
                    continue
            if sent:
                try:
                    await message_obj.delete()
                except Exception:
                    pass
                return

        if getattr(message_obj, "photo", None) or getattr(message_obj, "video", None) or getattr(message_obj, "animation", None) or getattr(message_obj, "caption", None):
            try:
                await message_obj.edit_caption(caption=text, reply_markup=reply_markup, parse_mode="HTML")
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():
                    return
            except Exception:
                pass
        if cover_media:
            for media_cls in (InputMediaPhoto, InputMediaVideo, InputMediaAnimation):
                try:
                    await message_obj.edit_media(media_cls(media=cover_media, caption=text, parse_mode="HTML"), reply_markup=reply_markup)
                    return
                except TelegramBadRequest as e:
                    if "not modified" in str(e).lower():
                        return
                except Exception:
                    continue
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
            await message_obj.reply_photo(cover_media, caption=text, parse_mode="HTML", reply_markup=reply_markup)
            return
        except Exception:
            try:
                await message_obj.reply_video(cover_media, caption=text, parse_mode="HTML", reply_markup=reply_markup)
                return
            except Exception:
                try:
                    await message_obj.reply_animation(cover_media, caption=text, parse_mode="HTML", reply_markup=reply_markup)
                    return
                except Exception:
                    pass
    await message_obj.reply(text, parse_mode="HTML", reply_markup=reply_markup)

@router.callback_query(F.data == "dm_shop")
@router.message(Command("shop"))
async def cmd_shop(event, db: AsyncSession, tab: str = "items", page: int = 1):
    is_callback = isinstance(event, CallbackQuery)
    user_id = event.from_user.id
    user_fname = event.from_user.first_name
    user_uname = event.from_user.username

    user = await get_or_create_user(db, user_id, user_uname, user_fname)
    unlocked = [t.strip().lower() for t in (user.unlocked_themes or "default").split(",")]
    shields = user.rob_shields or 0

    message_obj = event.message if is_callback else event
    is_group = message_obj.chat.type != "private"

    builder = InlineKeyboardBuilder()

    # Category Tab Row
    items_label = "• 🛡️ Items •" if tab == "items" else "🛡️ Items"
    themes_label = "• 🎨 Themes •" if tab == "themes" else "🎨 Themes"
    tab_row = [
        InlineKeyboardButton(text=items_label, callback_data="shop_tab:items:1"),
        InlineKeyboardButton(text=themes_label, callback_data="shop_tab:themes:1"),
        InlineKeyboardButton(text="👑 VIP Shop", callback_data="shop_vip:1"),
    ]
    from utils.winter import is_winter_event_active
    if is_winter_event_active(user_id=user_id):
        builder.row(*tab_row)
        builder.row(InlineKeyboardButton(text="❄️ Winter Event Shop (Snowflakes)", callback_data="winter_shop"))
    else:
        builder.row(*tab_row)

    if tab == "themes":
        theme_items = list(THEMES.items())
        per_page = 3
        total_pages = max(1, (len(theme_items) + per_page - 1) // per_page)
        page = max(1, min(page, total_pages))
        start_idx = (page - 1) * per_page
        page_themes = theme_items[start_idx:start_idx + per_page]

        lines = [
            f"🎨 <b>AniVerse Profile Themes</b> (Page {page}/{total_pages})\n",
            "Give your trainer profile card a custom look! Apply unlocked themes via <code>/settheme</code>.\n"
        ]
        for key, info in page_themes:
            status = "✅ <i>Unlocked</i>" if key in unlocked else f"<b>{info['price']:,} {config.CURRENCY_NAME}</b>"
            lines.append(f"{info['emoji']} <b>{info['name']}</b> — {status}\n<i>{info['description']}</i>")
            if key in unlocked:
                builder.row(InlineKeyboardButton(text=f"✅ {info['name']} (Unlocked)", callback_data="noop"))
            else:
                builder.row(InlineKeyboardButton(text=f"{info['emoji']} Buy {info['name']} ({info['price']//1000}k)", callback_data=f"buy_theme_{key}"))

        lines.append(f"\n{config.CURRENCY_EMOJI} <b>Your {config.CURRENCY_NAME}:</b> {user.coins:,} {config.CURRENCY_NAME}")
        text = lines[0] + "\n" + format_blockquote("\n".join(lines[1:]))

        if total_pages > 1:
            nav_row = []
            if page > 1:
                nav_row.append(InlineKeyboardButton(text="◀️ Prev", callback_data=f"shop_tab:themes:{page - 1}"))
            nav_row.append(InlineKeyboardButton(text=f"📄 {page}/{total_pages}", callback_data="noop"))
            if page < total_pages:
                nav_row.append(InlineKeyboardButton(text="Next ▶️", callback_data=f"shop_tab:themes:{page + 1}"))
            builder.row(*nav_row)
    else:
        text = (
            "🛒 <b>AniVerse Item Shop</b>\n\n"
            + format_blockquote(
                "Protect your Gold from thieves or switch tabs above to browse profile themes!\n\n"
                f"🛡️ <b>Rob Shield</b> — <b>{ROB_SHIELD_PRICE:,} {config.CURRENCY_NAME}</b>\n"
                "<i>Automatically blocks 1 /rob or /steal attempt against you.</i>\n"
                f"📦 <b>Owned Shields:</b> {shields}\n\n"
                f"{config.CURRENCY_EMOJI} <b>Your {config.CURRENCY_NAME}:</b> {user.coins:,} {config.CURRENCY_NAME}"
            )
        )
        builder.row(
            InlineKeyboardButton(text="🛡️ Buy 1× Shield (1k)", callback_data="buy_rob_shield:1"),
            InlineKeyboardButton(text="🛡️ Buy 5× Shields (5k)", callback_data="buy_rob_shield:5"),
        )

    if is_group:
        builder.row(InlineKeyboardButton(text="🗑️ Close Shop", callback_data="close_menu"))
    else:
        builder.row(InlineKeyboardButton(text=f"{get_emoji('back')} Back to Hub Menu", callback_data="dm_home"))

    kb = builder.as_markup()
    cover_media = get_cover_media("start")
    if is_callback:
        await send_or_edit_shop(event.message, cover_media, text, kb, is_callback=True)
        await event.answer()
    else:
        await send_or_edit_shop(event, cover_media, text, kb, is_callback=False)

@router.callback_query(F.data.startswith("shop_tab:"))
async def cb_shop_tab(callback: CallbackQuery, db: AsyncSession):
    parts = callback.data.split(":")
    tab = parts[1] if len(parts) > 1 else "items"
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
    await cmd_shop(callback, db, tab=tab, page=page)

@router.callback_query(F.data.startswith("buy_theme_"))
async def cb_buy_theme(callback: CallbackQuery, db: AsyncSession):
    theme_key = callback.data.replace("buy_theme_", "")
    theme_info = THEMES.get(theme_key)
    if not theme_info:
        await callback.answer("Invalid theme selection!", show_alert=True)
        return

    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    unlocked = [t.strip().lower() for t in (user.unlocked_themes or "default").split(",") if t.strip()]

    if theme_key in unlocked:
        await callback.answer(f"{get_plain_emoji('error')} You have already unlocked this theme!", show_alert=True)
        return

    if user.coins < theme_info["price"]:
        from utils.formatters import format_currency
        await callback.answer(f"{get_plain_emoji('error')} You need {format_currency(theme_info['price'])}! Balance: {format_currency(user.coins)}", show_alert=True)
        return
    user.coins -= theme_info["price"]
    unlocked.append(theme_key)
    user.unlocked_themes = ",".join(unlocked)
    user.selected_theme = theme_key
    await db.commit()

    theme_keys = list(THEMES.keys())
    page = (theme_keys.index(theme_key) // 3) + 1 if theme_key in theme_keys else 1
    await callback.answer(f"{get_plain_emoji('party')} Unlocked & Applied {theme_info['name']} successfully!", show_alert=True)
    await cmd_shop(callback, db, tab="themes", page=page)

@router.callback_query((F.data == "buy_rob_shield") | F.data.startswith("buy_rob_shield:"))
async def cb_buy_rob_shield(callback: CallbackQuery, db: AsyncSession):
    qty = 1
    if ":" in callback.data:
        try:
            qty = max(1, int(callback.data.split(":")[1]))
        except ValueError:
            qty = 1
    total_cost = ROB_SHIELD_PRICE * qty

    user = await get_or_create_user(db, callback.from_user.id, callback.from_user.username, callback.from_user.first_name)
    if user.coins < total_cost:
        from utils.formatters import format_currency
        await callback.answer(
            f"{get_plain_emoji('error')} You need {format_currency(total_cost)}! Balance: {format_currency(user.coins)}",
            show_alert=True
        )
        return

    user.coins -= total_cost
    user.rob_shields = (user.rob_shields or 0) + qty
    await db.commit()

    await callback.answer(
        f"{get_plain_emoji('shield')} Purchased {qty}× Rob Shield! You now have {user.rob_shields} active shield(s).",
        show_alert=True
    )
    await cmd_shop(callback, db, tab="items", page=1)

@router.message(Command("vipshop"))
async def cmd_vipshop(message: Message, db: AsyncSession):
    await render_vip_shop(message, db, slot_idx=1)

@router.callback_query(F.data.startswith("shop_vip:"))
async def cb_shop_vip(callback: CallbackQuery, db: AsyncSession):
    try:
        slot_idx = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        slot_idx = 1
    await render_vip_shop(callback, db, slot_idx=slot_idx)

async def render_vip_shop(event, db: AsyncSession, slot_idx: int = 1):
    is_callback = isinstance(event, CallbackQuery)
    user_id = event.from_user.id
    user = await get_or_create_user(db, user_id, event.from_user.username, event.from_user.first_name)

    from utils.winter import is_premium_user
    if not is_premium_user(user):
        msg_text = f"{get_plain_emoji('crown')} VIP Shop is exclusive to VIP members! Use /vipplan to upgrade."
        if is_callback:
            await event.answer(msg_text, show_alert=True)
        else:
            await event.reply(f"{get_emoji('crown')} <b>VIP Shop is exclusive to VIP members!</b>\nUse /vipplan to view plans &amp; perks.", parse_mode="HTML")
        return

    from utils.vip_shop import (
        get_daily_vip_shop_characters,
        get_vip_shop_cycle_info,
        get_vip_shop_price,
        get_vip_shop_purchased_ids,
    )

    chars = await get_daily_vip_shop_characters(db)
    _, refresh_in = get_vip_shop_cycle_info()
    message_obj = event.message if is_callback else event
    is_group = message_obj.chat.type != "private"

    if not chars:
        no_chars_text = (
            f"{get_emoji('crown')} <b>ANIVERSE VIP SHOP</b>\n\n"
            + format_blockquote(
                "No eligible rare/limited characters are currently available in the database for the VIP Shop.\n"
                f"⏳ <b>Next Refresh:</b> {refresh_in} (5:00 AM IST)"
            )
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text="🛒 Back to Shop", callback_data="shop_tab:items:1"))
        if is_callback:
            await send_or_edit_shop(message_obj, get_cover_media("start"), no_chars_text, builder.as_markup(), is_callback=True, prefer_edit_media=True)
            await event.answer()
        else:
            await send_or_edit_shop(message_obj, get_cover_media("start"), no_chars_text, builder.as_markup(), is_callback=False)
        return

    total = len(chars)
    slot_idx = max(1, min(slot_idx, total))
    char = chars[slot_idx - 1]
    price = get_vip_shop_price(char.rarity)
    bought_ids = await get_vip_shop_purchased_ids(db, user_id)
    already_bought = char.id in bought_ids
    r_emoji = get_rarity_emoji(char.rarity)

    text = (
        f"{get_emoji('crown')} <b>ANIVERSE VIP EXCLUSIVE SHOP</b> ({slot_idx}/{total})\n\n"
        + format_blockquote(
            f"🆔 <b>ID:</b> #{char.id}\n"
            f"🌟 <b>Name:</b> {escape_html(char.name)}\n"
            f"📺 <b>Anime:</b> {escape_html(char.anime)}\n"
            f"💎 <b>Rarity:</b> {r_emoji} {escape_html(char.rarity)}\n"
            f"{config.CURRENCY_EMOJI} <b>Price:</b> <b>{price:,} {config.CURRENCY_NAME}</b>\n\n"
            f"⏳ <b>Daily Refresh:</b> {refresh_in} (5:00 AM IST)\n"
            f"{config.CURRENCY_EMOJI} <b>Your {config.CURRENCY_NAME}:</b> {user.coins:,} {config.CURRENCY_NAME}"
        )
    )

    builder = InlineKeyboardBuilder()
    if already_bought:
        builder.row(InlineKeyboardButton(text="✅ Purchased Today", callback_data="noop"))
    else:
        builder.row(InlineKeyboardButton(text=f"🛒 Buy for {price:,} {config.CURRENCY_NAME}", callback_data=f"vip_shop_buy:{char.id}:{slot_idx}"))

    if total > 1:
        prev_slot = total if slot_idx == 1 else slot_idx - 1
        next_slot = 1 if slot_idx == total else slot_idx + 1
        builder.row(
            InlineKeyboardButton(text="◀️ Prev", callback_data=f"shop_vip:{prev_slot}"),
            InlineKeyboardButton(text=f"👑 {slot_idx}/{total}", callback_data="noop"),
            InlineKeyboardButton(text="Next ▶️", callback_data=f"shop_vip:{next_slot}"),
        )

    nav_bottom = [InlineKeyboardButton(text="🛒 Main Shop", callback_data="shop_tab:items:1")]
    if is_group:
        nav_bottom.append(InlineKeyboardButton(text="🗑️ Close", callback_data="close_menu"))
    else:
        nav_bottom.append(InlineKeyboardButton(text="🏠 Hub", callback_data="dm_home"))
    builder.row(*nav_bottom)

    media_url = char.image_url or get_cover_media("start")
    if is_callback:
        await send_or_edit_shop(message_obj, media_url, text, builder.as_markup(), is_callback=True, prefer_edit_media=True)
        await event.answer()
    else:
        await send_or_edit_shop(message_obj, media_url, text, builder.as_markup(), is_callback=False)

@router.callback_query(F.data.startswith("vip_shop_buy:"))
async def cb_vip_shop_buy(callback: CallbackQuery, db: AsyncSession):
    parts = callback.data.split(":")
    if len(parts) < 3 or not parts[1].isdigit():
        await callback.answer("Invalid VIP shop item.", show_alert=True)
        return
    char_id = int(parts[1])
    slot_idx = int(parts[2]) if parts[2].isdigit() else 1

    user_id = callback.from_user.id
    user = await get_or_create_user(db, user_id, callback.from_user.username, callback.from_user.first_name)

    from utils.winter import is_premium_user
    if not is_premium_user(user):
        await callback.answer(f"{get_plain_emoji('crown')} VIP Shop is exclusive to VIP members!", show_alert=True)
        return

    from utils.vip_shop import (
        get_daily_vip_shop_characters,
        get_vip_shop_price,
        get_vip_shop_purchased_ids,
        record_vip_shop_purchase,
    )

    chars = await get_daily_vip_shop_characters(db)
    target_char = next((c for c in chars if c.id == char_id), None)
    if not target_char:
        await callback.answer(f"{get_plain_emoji('warning')} Shop has refreshed! Reloading today's lineup...", show_alert=True)
        await render_vip_shop(callback, db, slot_idx=1)
        return

    bought_ids = await get_vip_shop_purchased_ids(db, user_id)
    if char_id in bought_ids:
        await callback.answer(f"{get_plain_emoji('error')} You already purchased this character today!", show_alert=True)
        return

    price = get_vip_shop_price(target_char.rarity)
    if user.coins < price:
        from utils.formatters import format_currency
        await callback.answer(
            f"{get_plain_emoji('error')} You need {format_currency(price)}! Balance: {format_currency(user.coins)}",
            show_alert=True
        )
        return

    user.coins -= price
    db.add(UserCharacter(user_id=user_id, character_id=target_char.id, nickname=target_char.name))
    await record_vip_shop_purchase(db, user_id, target_char.id)
    await db.commit()

    await callback.answer(
        f"{get_plain_emoji('party')} Purchased {target_char.name} ({target_char.rarity}) for {price:,} {config.CURRENCY_NAME}!",
        show_alert=True
    )
    await render_vip_shop(callback, db, slot_idx=slot_idx)

@router.callback_query(F.data == "close_menu")
async def cb_close_menu(callback: CallbackQuery):
    try:
        await callback.message.delete()
    except Exception:
        pass
