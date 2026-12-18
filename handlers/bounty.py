import datetime
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import joinedload

import config
from database.models import Character, UserCharacter, CharacterBounty
from utils.emojis import get_emoji, get_plain_emoji
from utils.formatters import format_blockquote, get_rarity_emoji, escape_html
from handlers.start import get_or_create_user

router = Router()

MIN_BOUNTY_GOLD = 1000
MAX_OPEN_BOUNTIES_PER_USER = 5
BOUNTIES_PER_PAGE = 5


@router.message(Command("bounty", "bounties"))
async def cmd_bounty(message: Message, db: AsyncSession):
    parts = (message.text or "").strip().split()
    user_id = message.from_user.id
    user = await get_or_create_user(db, user_id, message.from_user.username, message.from_user.first_name)

    # /bounty <char_id> <gold> -> Post a new bounty
    if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
        char_id = int(parts[1])
        reward_gold = int(parts[2])

        if reward_gold < MIN_BOUNTY_GOLD:
            await message.reply(
                f"{get_emoji('error')} Minimum bounty reward is <b>{MIN_BOUNTY_GOLD:,} {config.CURRENCY_NAME}</b>!",
                parse_mode="HTML"
            )
            return

        if user.coins < reward_gold:
            await message.reply(
                f"{get_emoji('error')} Not enough {config.CURRENCY_NAME}! You need <b>{reward_gold:,}</b>, balance: <b>{user.coins:,}</b>.",
                parse_mode="HTML"
            )
            return

        open_count = (await db.execute(
            select(func.count(CharacterBounty.id)).where(
                CharacterBounty.poster_id == user_id,
                CharacterBounty.status == "open"
            )
        )).scalar() or 0

        if open_count >= MAX_OPEN_BOUNTIES_PER_USER:
            await message.reply(
                f"{get_emoji('warning')} You can only have <b>{MAX_OPEN_BOUNTIES_PER_USER}</b> open bounties at a time! Cancel an old one first.",
                parse_mode="HTML"
            )
            return

        char = await db.get(Character, char_id)
        if not char:
            await message.reply(f"{get_emoji('error')} Character <b>#{char_id}</b> not found!", parse_mode="HTML")
            return

        user.coins -= reward_gold
        bounty = CharacterBounty(
            poster_id=user_id,
            character_id=char.id,
            reward_coins=reward_gold,
            status="open"
        )
        db.add(bounty)
        await db.commit()
        await db.refresh(bounty)

        r_emoji = get_rarity_emoji(char.rarity)
        card = (
            f"📜 <b>WANTED BOUNTY POSTED!</b>\n\n"
            + format_blockquote(
                f"🔖 <b>Bounty ID:</b> #{bounty.id}\n"
                f"🆔 <b>Target:</b> #{char.id} — <b>{escape_html(char.name)}</b>\n"
                f"📺 <b>Anime:</b> {escape_html(char.anime)}\n"
                f"💎 <b>Rarity:</b> {r_emoji} {escape_html(char.rarity)}\n"
                f"{config.CURRENCY_EMOJI} <b>Reward Escrowed:</b> <b>{reward_gold:,} {config.CURRENCY_NAME}</b>\n\n"
                "<i>Anyone owning this character can use /bounty to fulfill &amp; claim it in 1 click!</i>"
            )
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text="📜 View Bounty Board", callback_data="bounty_page:1"))
        await message.reply(card, parse_mode="HTML", reply_markup=builder.as_markup())
        return

    if len(parts) > 1 and parts[1].lower() not in ("board", "list", "all"):
        help_text = (
            "📜 <b>WANTED BOUNTY USAGE</b>\n\n"
            + format_blockquote(
                "Post a Gold bounty for any character you want:\n"
                "• <code>/bounty &lt;char_id&gt; &lt;gold&gt;</code>\n"
                "<i>Example:</i> <code>/bounty 818 50000</code>\n\n"
                "• <code>/bounty</code> — Browse &amp; claim open bounties"
            )
        )
        await message.reply(help_text, parse_mode="HTML")
        return

    await render_bounty_board(message, db, page=1, my_only=False, is_callback=False)


async def render_bounty_board(event, db: AsyncSession, page: int = 1, my_only: bool = False, is_callback: bool = False):
    user_id = event.from_user.id
    stmt = (
        select(CharacterBounty)
        .options(joinedload(CharacterBounty.character), joinedload(CharacterBounty.poster))
        .where(CharacterBounty.status == "open")
    )
    if my_only:
        stmt = stmt.where(CharacterBounty.poster_id == user_id)
    stmt = stmt.order_by(CharacterBounty.reward_coins.desc(), CharacterBounty.id.desc())

    res = await db.execute(stmt)
    bounties = res.scalars().all()

    total = len(bounties)
    total_pages = max(1, (total + BOUNTIES_PER_PAGE - 1) // BOUNTIES_PER_PAGE)
    page = max(1, min(page, total_pages))
    start_idx = (page - 1) * BOUNTIES_PER_PAGE
    page_items = bounties[start_idx:start_idx + BOUNTIES_PER_PAGE]

    # Check which characters the current user owns so we can highlight claimable ones
    owned_res = await db.execute(
        select(UserCharacter.character_id).where(UserCharacter.user_id == user_id).distinct()
    )
    owned_char_ids = set(owned_res.scalars().all())

    title = "📋 <b>MY OPEN BOUNTIES</b>" if my_only else "📜 <b>WANTED / CHARACTER BOUNTY BOARD</b>"
    builder = InlineKeyboardBuilder()

    if not page_items:
        body = (
            "You have no open bounties.\nPost one with <code>/bounty &lt;char_id&gt; &lt;gold&gt;</code>!"
            if my_only
            else "No open bounties right now!\nPost one with <code>/bounty &lt;char_id&gt; &lt;gold&gt;</code> (min 1,000 Gold)."
        )
    else:
        lines = ["<i>Click any bounty below to inspect or claim in 1 click!</i>\n"]
        for b in page_items:
            c = b.character
            p_name = escape_html(b.poster.first_name) if (b.poster and b.poster.first_name) else f"User {b.poster_id}"
            r_emoji = get_rarity_emoji(c.rarity) if c else "⚪"
            c_name = escape_html(c.name) if c else f"Char #{b.character_id}"
            can_claim = (b.character_id in owned_char_ids) and (b.poster_id != user_id)
            tag = "✅" if can_claim else "🔖"
            lines.append(
                f"{tag} <b>#{b.id}</b> | {r_emoji} <b>{c_name}</b> (<code>#{b.character_id}</code>)\n"
                f"   └ {config.CURRENCY_EMOJI} <b>{b.reward_coins:,} Gold</b> • by {p_name}"
            )
            btn_label = f"{tag} #{b.id}: {c.name[:16] if c else b.character_id} ({b.reward_coins:,}🪙)"
            builder.row(InlineKeyboardButton(text=btn_label, callback_data=f"bounty_view:{b.id}"))
        body = "\n".join(lines)

    if total_pages > 1:
        prefix = "bounty_my" if my_only else "bounty_page"
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="◀️ Prev", callback_data=f"{prefix}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"📄 {page}/{total_pages}", callback_data="noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton(text="Next ▶️", callback_data=f"{prefix}:{page + 1}"))
        builder.row(*nav)

    toggle_btn = (
        InlineKeyboardButton(text="📜 All Bounties", callback_data="bounty_page:1")
        if my_only
        else InlineKeyboardButton(text="📋 My Bounties", callback_data="bounty_my:1")
    )
    builder.row(toggle_btn, InlineKeyboardButton(text="🗑️ Close", callback_data="close_menu"))

    text = f"{title} ({total})\n\n" + format_blockquote(body)
    if is_callback:
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
        await event.answer()
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("bounty_page:"))
async def cb_bounty_page(callback: CallbackQuery, db: AsyncSession):
    page = int(callback.data.split(":")[1]) if callback.data.split(":")[1].isdigit() else 1
    await render_bounty_board(callback, db, page=page, my_only=False, is_callback=True)


@router.callback_query(F.data.startswith("bounty_my:"))
async def cb_bounty_my(callback: CallbackQuery, db: AsyncSession):
    page = int(callback.data.split(":")[1]) if callback.data.split(":")[1].isdigit() else 1
    await render_bounty_board(callback, db, page=page, my_only=True, is_callback=True)


@router.callback_query(F.data.startswith("bounty_view:"))
async def cb_bounty_view(callback: CallbackQuery, db: AsyncSession):
    bounty_id = int(callback.data.split(":")[1])
    stmt = (
        select(CharacterBounty)
        .options(joinedload(CharacterBounty.character), joinedload(CharacterBounty.poster))
        .where(CharacterBounty.id == bounty_id)
    )
    bounty = (await db.execute(stmt)).scalar_one_or_none()
    if not bounty or bounty.status != "open":
        await callback.answer(f"{get_plain_emoji('error')} This bounty is no longer open!", show_alert=True)
        await render_bounty_board(callback, db, page=1, my_only=False, is_callback=True)
        return

    user_id = callback.from_user.id
    c = bounty.character
    r_emoji = get_rarity_emoji(c.rarity) if c else "⚪"
    poster_name = escape_html(bounty.poster.first_name) if (bounty.poster and bounty.poster.first_name) else f"User {bounty.poster_id}"

    owned_count = (await db.execute(
        select(func.count(UserCharacter.id)).where(
            UserCharacter.user_id == user_id,
            UserCharacter.character_id == bounty.character_id
        )
    )).scalar() or 0

    text = (
        f"📜 <b>BOUNTY #{bounty.id} DETAILS</b>\n\n"
        + format_blockquote(
            f"🆔 <b>Character:</b> #{bounty.character_id} — <b>{escape_html(c.name) if c else 'Unknown'}</b>\n"
            f"📺 <b>Anime:</b> {escape_html(c.anime) if c else 'Unknown'}\n"
            f"💎 <b>Rarity:</b> {r_emoji} {escape_html(c.rarity) if c else 'Unknown'}\n"
            f"{config.CURRENCY_EMOJI} <b>Reward:</b> <b>{bounty.reward_coins:,} {config.CURRENCY_NAME}</b>\n"
            f"👤 <b>Posted By:</b> {poster_name}\n"
            f"🎒 <b>You Own:</b> {owned_count} cop{'y' if owned_count == 1 else 'ies'}"
        )
    )

    builder = InlineKeyboardBuilder()
    if bounty.poster_id == user_id:
        builder.row(InlineKeyboardButton(text="❌ Cancel & Refund Gold", callback_data=f"bounty_cancel:{bounty.id}"))
    elif owned_count > 0:
        builder.row(InlineKeyboardButton(text=f"💰 Fulfill & Claim ({bounty.reward_coins:,} 🪙)", callback_data=f"bounty_claim:{bounty.id}"))
    else:
        builder.row(InlineKeyboardButton(text="🔒 You don't own this character", callback_data="noop"))

    builder.row(InlineKeyboardButton(text="◀️ Back to Board", callback_data="bounty_page:1"))
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("bounty_claim:"))
async def cb_bounty_claim(callback: CallbackQuery, db: AsyncSession):
    bounty_id = int(callback.data.split(":")[1])
    claimer_id = callback.from_user.id

    stmt = (
        select(CharacterBounty)
        .options(joinedload(CharacterBounty.character))
        .where(CharacterBounty.id == bounty_id)
    )
    bounty = (await db.execute(stmt)).scalar_one_or_none()
    if not bounty or bounty.status != "open":
        await callback.answer(f"{get_plain_emoji('error')} This bounty has already been claimed or cancelled!", show_alert=True)
        return

    if bounty.poster_id == claimer_id:
        await callback.answer(f"{get_plain_emoji('error')} You cannot claim your own bounty!", show_alert=True)
        return

    # Find 1 copy owned by the claimer
    uc_res = await db.execute(
        select(UserCharacter).where(
            UserCharacter.user_id == claimer_id,
            UserCharacter.character_id == bounty.character_id
        ).limit(1)
    )
    uc = uc_res.scalar_one_or_none()
    if not uc:
        await callback.answer(f"{get_plain_emoji('error')} You don't own this character anymore!", show_alert=True)
        return

    claimer = await get_or_create_user(db, claimer_id, callback.from_user.username, callback.from_user.first_name)

    # Transfer character ownership to poster & credit reward to claimer
    uc.user_id = bounty.poster_id
    uc.caught_at = datetime.datetime.utcnow()

    # Clear favorite if claimer has 0 remaining copies of this character
    if claimer.favorite_character_id == bounty.character_id:
        rem = (await db.execute(
            select(func.count(UserCharacter.id)).where(
                UserCharacter.user_id == claimer_id,
                UserCharacter.character_id == bounty.character_id,
                UserCharacter.id != uc.id
            )
        )).scalar() or 0
        if rem == 0:
            claimer.favorite_character_id = None

    claimer.coins += bounty.reward_coins
    bounty.status = "claimed"
    bounty.claimer_id = claimer_id
    bounty.claimed_at = datetime.datetime.utcnow()
    await db.commit()

    char_name = escape_html(bounty.character.name) if bounty.character else f"#{bounty.character_id}"
    await callback.answer(
        f"{get_plain_emoji('party')} Sold {bounty.character.name if bounty.character else bounty.character_id} for {bounty.reward_coins:,} Gold!",
        show_alert=True
    )

    # Notify the bounty poster in DM (best-effort)
    try:
        await callback.bot.send_message(
            bounty.poster_id,
            f"📜 <b>BOUNTY #{bounty.id} FULFILLED!</b>\n\n"
            f"<b>{escape_html(callback.from_user.first_name)}</b> claimed your bounty and sent you "
            f"<b>#{bounty.character_id} {char_name}</b> for <b>{bounty.reward_coins:,} {config.CURRENCY_NAME}</b>!",
            parse_mode="HTML"
        )
    except Exception:
        pass

    text = (
        f"{get_emoji('party')} <b>BOUNTY #{bounty.id} CLAIMED!</b>\n\n"
        + format_blockquote(
            f"🆔 <b>Character Sent:</b> #{bounty.character_id} — <b>{char_name}</b>\n"
            f"{config.CURRENCY_EMOJI} <b>Earned:</b> <b>+{bounty.reward_coins:,} {config.CURRENCY_NAME}</b>\n"
            f"💳 <b>New Balance:</b> {claimer.coins:,} {config.CURRENCY_NAME}"
        )
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📜 Back to Bounty Board", callback_data="bounty_page:1"))
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("bounty_cancel:"))
async def cb_bounty_cancel(callback: CallbackQuery, db: AsyncSession):
    bounty_id = int(callback.data.split(":")[1])
    user_id = callback.from_user.id

    bounty = await db.get(CharacterBounty, bounty_id)
    if not bounty or bounty.status != "open":
        await callback.answer(f"{get_plain_emoji('error')} Bounty is already closed!", show_alert=True)
        return
    if bounty.poster_id != user_id:
        await callback.answer(f"{get_plain_emoji('error')} Only the bounty poster can cancel it!", show_alert=True)
        return

    poster = await get_or_create_user(db, user_id, callback.from_user.username, callback.from_user.first_name)
    poster.coins += bounty.reward_coins
    bounty.status = "cancelled"
    await db.commit()

    await callback.answer(f"{get_plain_emoji('success')} Bounty #{bounty.id} cancelled & {bounty.reward_coins:,} Gold refunded!", show_alert=True)
    await render_bounty_board(callback, db, page=1, my_only=True, is_callback=True)
