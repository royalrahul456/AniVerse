import config
from utils.emojis import get_emoji
from utils.formatters import format_blockquote, get_rarity_emoji, escape_html


async def send_character_dm(
    bot,
    receiver_id: int,
    character,
    sender_name: str = "AniVerse",
    code_str: str = None,
) -> bool:
    """Sends a DM to `receiver_id` with the character's photo/video/animation and a warm message."""
    if not bot or not receiver_id or not character:
        return False

    r_emoji = get_rarity_emoji(character.rarity)
    if code_str:
        header = "💖 <b>Redeem Character Delivered With Love!</b>"
        top_line = f"🎫 <b>Code:</b> <code>{escape_html(code_str)}</code>"
    else:
        header = "💖 <b>A Character Was Sent to You With Love!</b>"
        top_line = f"{get_emoji('gift')} <b>From:</b> {escape_html(sender_name)}"

    caption = (
        f"{header}\n\n"
        + format_blockquote(
            f"{top_line}\n"
            f"🌟 <b>Character:</b> {escape_html(character.name)}\n"
            f"{get_emoji('tv')} <b>Anime:</b> {escape_html(character.anime)}\n"
            f"{r_emoji} <b>Rarity:</b> {escape_html(character.rarity)}\n"
            f"{get_emoji('id')} <b>ID:</b> #{character.id}\n\n"
            "<i>Added to your /harem!</i>"
        )
    )

    media_url = (character.image_url or "").strip()
    if media_url:
        for send_fn in (bot.send_photo, bot.send_video, bot.send_animation):
            try:
                await send_fn(receiver_id, media_url, caption=caption, parse_mode="HTML")
                return True
            except Exception:
                continue

    try:
        await bot.send_message(receiver_id, caption, parse_mode="HTML")
        return True
    except Exception:
        return False


async def send_gold_dm(
    bot,
    receiver_id: int,
    amount: int,
    new_balance: int,
    sender_name: str = "AniVerse",
    code_str: str = None,
) -> bool:
    """Sends a DM to `receiver_id` notifying them of gifted/given/redeemed Gold."""
    if not bot or not receiver_id:
        return False

    if code_str:
        header = f"💖 <b>Redeem {config.CURRENCY_NAME} Delivered With Love!</b>"
        top_line = f"🎫 <b>Code:</b> <code>{escape_html(code_str)}</code>"
    else:
        header = f"💖 <b>{config.CURRENCY_NAME} Sent to You With Love!</b>"
        top_line = f"{get_emoji('gift')} <b>From:</b> {escape_html(sender_name)}"

    text = (
        f"{header}\n\n"
        + format_blockquote(
            f"{top_line}\n"
            f"{get_emoji('coin')} <b>Amount:</b> <b>+{amount:,} {config.CURRENCY_NAME}</b>\n"
            f"💳 <b>New Balance:</b> <code>{new_balance:,} {config.CURRENCY_NAME}</code>"
        )
    )
    try:
        await bot.send_message(receiver_id, text, parse_mode="HTML")
        return True
    except Exception:
        return False
