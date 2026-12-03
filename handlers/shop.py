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

async def send_or_edit_shop(message_obj, cover_media: str, text: str, reply_markup, is_callback: bool):
    if is_callback:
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
    ]
    from utils.winter import is_winter_event_active
    if is_winter_event_active(user_id=user_id):
        tab_row.append(InlineKeyboardButton(text="❄️ Winter", callback_data="winter_shop"))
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

@router.callback_query(F.data == "close_menu")
async def cb_close_menu(callback: CallbackQuery):
    try:
        await callback.message.delete()
    except Exception:
        pass
