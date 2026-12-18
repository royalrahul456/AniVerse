from typing import Dict, List, Set, Tuple
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

import config
from database.models import Character, UserCharacter, UserAnimeSetClaim
from utils.emojis import get_emoji, get_plain_emoji
from utils.formatters import format_blockquote, escape_html, get_rarity_emoji
from handlers.start import get_or_create_user

router = Router()

SETS_PER_PAGE = 6


def calc_set_reward(total_chars: int) -> int:
    """Calculates Gold reward for completing 100% of an anime set (min 2k, max 50k)."""
    return min(50000, max(2000, total_chars * 1500))


def _mini_bar(owned: int, total: int, length: int = 8) -> str:
    if total <= 0:
        return "░" * length
    filled = int(length * min(1.0, owned / total))
    return "█" * filled + "░" * (length - filled)


async def compute_user_anime_sets(db: AsyncSession, user_id: int) -> Tuple[List[dict], Set[str]]:
    """Computes completion stats for every anime in the DB for `user_id`."""
    chars_res = await db.execute(select(Character))
    all_chars = chars_res.scalars().all()

    owned_res = await db.execute(
        select(UserCharacter.character_id).where(UserCharacter.user_id == user_id).distinct()
    )
    owned_ids = set(owned_res.scalars().all())

    claimed_res = await db.execute(
        select(UserAnimeSetClaim.anime_name).where(UserAnimeSetClaim.user_id == user_id)
    )
    claimed_keys = {name.strip().lower() for name in claimed_res.scalars().all() if name}

    grouped: Dict[str, dict] = {}
    for c in all_chars:
        raw_anime = (c.anime or "Unknown").strip()
        key = raw_anime.lower()
        entry = grouped.setdefault(key, {
            "key": key,
            "anime": raw_anime,
            "chars": [],
            "owned": 0,
            "missing": [],
        })
        entry["chars"].append(c)
        if c.id in owned_ids:
            entry["owned"] += 1
        else:
            entry["missing"].append(c)

    sets_list: List[dict] = []
    for entry in grouped.values():
        total = len(entry["chars"])
        owned = entry["owned"]
        pct = (owned / total * 100) if total > 0 else 0.0
        is_complete = total > 0 and owned >= total
        is_claimed = entry["key"] in claimed_keys
        reward = calc_set_reward(total)
        sets_list.append({
            "key": entry["key"],
            "anime": entry["anime"],
            "owned": owned,
            "total": total,
            "pct": pct,
            "is_complete": is_complete,
            "is_claimed": is_claimed,
            "reward": reward,
            "missing": sorted(entry["missing"], key=lambda x: x.id),
        })

    # Sort: 1) Claimable (100% & unclaimed), 2) In progress (highest % first), 3) Already claimed
    sets_list.sort(key=lambda s: (
        0 if (s["is_complete"] and not s["is_claimed"]) else (2 if s["is_claimed"] else 1),
        -s["pct"],
        -s["total"],
        s["anime"].lower(),
    ))
    return sets_list, claimed_keys


@router.message(Command("sets", "set", "animesets"))
async def cmd_sets(message: Message, db: AsyncSession):
    parts = (message.text or "").strip().split(maxsplit=1)
    user_id = message.from_user.id
    await get_or_create_user(db, user_id, message.from_user.username, message.from_user.first_name)

    if len(parts) > 1 and parts[1].strip():
        query = parts[1].strip().lower()
        sets_list, _ = await compute_user_anime_sets(db, user_id)
        matches = [s for s in sets_list if query in s["key"]]
        if not matches:
            await message.reply(
                f"{get_emoji('error')} No anime set found matching <b>{escape_html(parts[1].strip())}</b>.",
                parse_mode="HTML"
            )
            return

        s = matches[0]
        status = (
            "✅ <b>Claimed!</b>" if s["is_claimed"]
            else ("🎁 <b>READY TO CLAIM!</b>" if s["is_complete"] else f"⏳ <b>{s['pct']:.1f}% Complete</b>")
        )
        missing_lines = []
        for mc in s["missing"][:15]:
            r_em = get_rarity_emoji(mc.rarity)
            missing_lines.append(f"• <code>#{mc.id}</code> {r_em} <b>{escape_html(mc.name)}</b> ({escape_html(mc.rarity)})")
        if len(s["missing"]) > 15:
            missing_lines.append(f"<i>...and {len(s['missing']) - 15} more</i>")
        missing_block = "\n".join(missing_lines) if missing_lines else "🎉 <i>You own every character in this anime!</i>"

        text = (
            f"📚 <b>ANIME SET: {escape_html(s['anime'])}</b>\n\n"
            + format_blockquote(
                f"📊 <b>Progress:</b> {s['owned']}/{s['total']} [<code>{_mini_bar(s['owned'], s['total'])}</code>]\n"
                f"🏅 <b>Status:</b> {status}\n"
                f"{config.CURRENCY_EMOJI} <b>Completion Bonus:</b> <b>{s['reward']:,} {config.CURRENCY_NAME}</b>\n\n"
                f"🔍 <b>Missing Characters:</b>\n{missing_block}"
            )
        )
        builder = InlineKeyboardBuilder()
        if s["is_complete"] and not s["is_claimed"]:
            builder.row(InlineKeyboardButton(text=f"🎁 Claim Ready Set (+{s['reward']:,} 🪙)", callback_data="sets_claim_all"))
        builder.row(InlineKeyboardButton(text="📚 All Anime Sets", callback_data="sets_page:1"))
        await message.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())
        return

    await render_sets_page(message, db, page=1, is_callback=False)


async def render_sets_page(event, db: AsyncSession, page: int = 1, is_callback: bool = False):
    user_id = event.from_user.id
    await get_or_create_user(db, user_id, event.from_user.username, event.from_user.first_name)

    sets_list, claimed_keys = await compute_user_anime_sets(db, user_id)
    claimable = [s for s in sets_list if s["is_complete"] and not s["is_claimed"]]

    total = len(sets_list)
    total_pages = max(1, (total + SETS_PER_PAGE - 1) // SETS_PER_PAGE)
    page = max(1, min(page, total_pages))
    start = (page - 1) * SETS_PER_PAGE
    page_items = sets_list[start:start + SETS_PER_PAGE]

    lines = [
        f"<i>Use <code>/sets &lt;anime&gt;</code> to view missing character IDs!</i>\n"
    ]
    if not page_items:
        lines.append("No anime characters in database yet.")
    else:
        for s in page_items:
            if s["is_claimed"]:
                icon = "✅"
                tag = "<i>Claimed</i>"
            elif s["is_complete"]:
                icon = "🎁"
                tag = f"<b>READY (+{s['reward']:,} 🪙)</b>"
            else:
                icon = "📚"
                tag = f"Reward: {s['reward']:,} 🪙"
            lines.append(
                f"{icon} <b>{escape_html(s['anime'])}</b> ({s['owned']}/{s['total']} • {s['pct']:.0f}%)\n"
                f"   └ <code>[{_mini_bar(s['owned'], s['total'])}]</code> {tag}"
            )

    text = (
        f"📚 <b>ANIME SET COMPLETION</b> ({len(claimed_keys)}/{total} Sets)\n\n"
        + format_blockquote("\n".join(lines))
    )

    builder = InlineKeyboardBuilder()
    if claimable:
        total_bonus = sum(s["reward"] for s in claimable)
        builder.row(InlineKeyboardButton(
            text=f"🎁 Claim {len(claimable)} Ready Set(s) (+{total_bonus:,} 🪙)",
            callback_data="sets_claim_all"
        ))

    if total_pages > 1:
        nav = []
        if page > 1:
            nav.append(InlineKeyboardButton(text="◀️ Prev", callback_data=f"sets_page:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"📄 {page}/{total_pages}", callback_data="noop"))
        if page < total_pages:
            nav.append(InlineKeyboardButton(text="Next ▶️", callback_data=f"sets_page:{page + 1}"))
        builder.row(*nav)

    builder.row(InlineKeyboardButton(text="🗑️ Close", callback_data="close_menu"))

    if is_callback:
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
        await event.answer()
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=builder.as_markup())


@router.callback_query(F.data.startswith("sets_page:"))
async def cb_sets_page(callback: CallbackQuery, db: AsyncSession):
    page = int(callback.data.split(":")[1]) if callback.data.split(":")[1].isdigit() else 1
    await render_sets_page(callback, db, page=page, is_callback=True)


@router.callback_query(F.data == "sets_claim_all")
async def cb_sets_claim_all(callback: CallbackQuery, db: AsyncSession):
    user_id = callback.from_user.id
    user = await get_or_create_user(db, user_id, callback.from_user.username, callback.from_user.first_name)

    sets_list, _ = await compute_user_anime_sets(db, user_id)
    claimable = [s for s in sets_list if s["is_complete"] and not s["is_claimed"]]
    if not claimable:
        await callback.answer(f"{get_plain_emoji('warning')} No completed sets ready to claim!", show_alert=True)
        return

    total_reward = 0
    for s in claimable:
        db.add(UserAnimeSetClaim(
            user_id=user_id,
            anime_name=s["anime"],
            reward_coins=s["reward"]
        ))
        total_reward += s["reward"]

    user.coins = (user.coins or 0) + total_reward
    await db.commit()

    await callback.answer(
        f"{get_plain_emoji('party')} Claimed {len(claimable)} Anime Set(s) for +{total_reward:,} {config.CURRENCY_NAME}!",
        show_alert=True
    )
    await render_sets_page(callback, db, page=1, is_callback=True)
