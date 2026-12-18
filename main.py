from utils.emojis import get_emoji
import asyncio
import json
import logging
import sys
import os
import re
import collections
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.types import BotCommand
from sqlalchemy import select, delete, func

import config
from database.database import init_db, AsyncSessionLocal
from database.models import Character, RarityType, UserDailyLimit, BotAdmin, GroupSettings, User
from handlers import start, profile, catch, shop, games, trade, admin, xo, inline_query, redeem, auction, social, winter_event, wordguess, bounty, achievements, sets, market

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

# ----------------------------------------------------
# LOG BUFFER DIAGNOSTICS FOR RENDER
# ----------------------------------------------------
log_buffer = collections.deque(maxlen=150)

class BufferLogHandler(logging.Handler):
    def emit(self, record):
        try:
            log_entry = self.format(record)
            log_buffer.append(log_entry)
        except Exception:
            pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

buf_handler = BufferLogHandler()
buf_handler.setFormatter(logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s"))
logging.getLogger().addHandler(buf_handler)

async def seed_characters():
    async with AsyncSessionLocal() as session:
        # Seed base RarityType entries if missing
        for r_name, r_info in config.RARITY_CONFIG.items():
            r_stmt = select(RarityType).where(RarityType.name.ilike(r_name))
            r_res = await session.execute(r_stmt)
            existing_rarity = r_res.scalar_one_or_none()
            if not existing_rarity:
                rarity_item = RarityType(
                    name=r_name.title(),
                    emoji=r_info["emoji"],
                    weight=r_info["weight"],
                    spawn_enabled=True,
                    claim_enabled=True,
                    claim_weight=r_info["weight"]
                )
                session.add(rarity_item)
        await session.commit()

        stmt = select(Character)
        res = await session.execute(stmt)
        existing = res.scalars().all()
        if not existing and os.path.exists("data/characters.json"):
            logger.info("Seeding initial starter characters into database...")
            with open("data/characters.json", "r") as f:
                data = json.load(f)
            for item in data:
                char = Character(
                    name=item["name"],
                    anime=item["anime"],
                    rarity=item["rarity"],
                    image_url=item.get("image_url")
                )
                session.add(char)
            await session.commit()
            logger.info(f"Successfully seeded {len(data)} characters!")

# ----------------------------------------------------
# COMMAND PREFIX NORMALIZATION & MIDDLEWARES
# ----------------------------------------------------
PREFIX_REGEX = re.compile(r'^(?:([.!])|ani([\s:./!]+)|ani)([a-zA-Z0-9_]+)(.*)$', re.IGNORECASE | re.DOTALL)

ALL_BOT_COMMANDS = {
    # Start / Help / Info
    "start", "help", "ping", "guide",
    # Profile & Collections
    "profile", "harem", "bag", "achievements", "achievement", "check", "cid", "search", "anime", "claim",
    "claimchance", "claimchances", "leaderboard", "settheme", "pay", "chk",
    "balance", "gift", "vipclaim", "vipplan", "vip", "premiumplan", "fav", "favorite",
    # Games & Arcade
    "games", "spin", "daily", "weekly", "monthly", "yearly", "coinflip",
    "dice", "dart", "trivia", "endmines", "mines", "scramble", "rob", "xo", "tictactoe",
    # Winter Event
    "winter", "event", "advent", "winterclaim", "winterquests", "quests", "snowball", "boss", "attack", "santa", "wintershop", "winterbox", "wintertop", "vipwinter", "toggleevent", "wintertoggle",
    # Catch & Guess
    "guess", "catch", "snatch", "nameguess", "togglenameguess",
    # Spawns & Settings
    "spawnsettings", "setspawn", "spawnchance", "changetime", "spawnrate", "spawnthreshold", "togglespawn", "resetallspawns", "resetspawns", "resetgroupspawns",
    # Auction & Trade & Shop & Redeem
    "auction", "bid", "cancelauction", "auctions", "auc", "shop", "trade", "gen", "redeem",
    # Anime Social & Roleplay
    "hug", "kiss", "pat", "slap", "cuddle", "poke", "tickle", "kill", "wave", "smile", "yeet",
    # Admin & Owner
    "give", "giv", "givechar", "givecoins", "addallchars", "giveallchars", "addallcollection", "giveallcollection", "giveall",
    "removeallcollection", "remallcollection", "clearcollection", "removeallchars", "takeallchars", "clearharem",
    "takechar", "removeuserchar", "remuserchar", "deluserchar", "take",
    "transfersnatches", "transfersnatch", "transferall", "transfercatches",
    "addrarity", "delrarity", "deleterarity", "editrarityemoji", "editrarity",
    "addtochance", "addchance", "removefromchance", "remchance", "delchance",
    "addtoclaim", "addclaim", "removefromclaim", "remclaim", "delclaim",
    "cancel", "addchar", "setimg", "updateimg", "setphoto", "deletechar", "delchar", "removechar",
    "setrarity", "spawn", "stats", "addpremium", "settag", "removepremium", "delpremium",
    "ownerhelp", "owner", "adminhelp", "admin", "spawnchances", "editspawnchance", "setspawnchance",
    "editclaimchance", "setclaimchance", "editchar", "editcharacter", "renameall", "editallname", "batchrename", "promote", "demote",
    "adminlist", "admins", "autoemojis", "toggleemojis", "togglepremiumemojis", "broadcast",
    "getemoji", "emojiname", "mapemoji", "setemojiid", "emojiaudit", "listmapped", "delmapped", "setcover"
}

def normalize_command_text(text: str) -> str:
    if not text:
        return text
    stripped = text.strip()
    if stripped.startswith("/"):
        first_word, *remainder = stripped.split(maxsplit=1)
        rest_part = (" " + remainder[0]) if remainder else ""
        cmd_part = first_word[1:]
        if "@" in cmd_part:
            cname, mention = cmd_part.split("@", 1)
            return f"/{cname.lower()}@{mention}{rest_part}"
        return f"/{cmd_part.lower()}{rest_part}"

    m = PREFIX_REGEX.match(stripped)
    if not m:
        return text
    dot_or_bang, ani_sep, cmd, rest = m.groups()
    cmd_lower = cmd.lower()
    if dot_or_bang or ani_sep or (cmd_lower in ALL_BOT_COMMANDS):
        return f"/{cmd_lower}{rest}"
    return text

class CommandPrefixMiddleware:
    """Normalizes commands starting with '.', '!', or 'ani ' into standard Telegram '/' commands."""
    async def __call__(self, handler, event, data):
        from aiogram.types import Message
        if isinstance(event, Message):
            if event.text:
                new_text = normalize_command_text(event.text)
                if new_text != event.text:
                    object.__setattr__(event, "text", new_text)
            if event.caption:
                new_caption = normalize_command_text(event.caption)
                if new_caption != event.caption:
                    object.__setattr__(event, "caption", new_caption)
        return await handler(event, data)

class CommandOwnerMiddleware:
    """Ensures inline buttons on command replies can only be pressed by the user who ran the command,
    while allowing intentionally shared/multiplayer buttons (spawns, duels, trades, auctions, etc.)."""
    PUBLIC_OR_MULTIPLAYER_PREFIXES = (
        "spawn_hint:",
        "ng_hint:",
        "ng_stop:",
        "xo_",
        "t_a:",
        "trade_",
        "bid_",
        "auc_",
        "who_has_",
        "noop",
    )

    async def __call__(self, handler, event, data):
        from aiogram.types import CallbackQuery
        if isinstance(event, CallbackQuery) and event.message:
            cb_data = event.data or ""
            if not any(cb_data.startswith(p) for p in self.PUBLIC_OR_MULTIPLAYER_PREFIXES):
                reply_msg = getattr(event.message, "reply_to_message", None)
                if reply_msg and reply_msg.from_user and not reply_msg.from_user.is_bot:
                    if event.from_user and event.from_user.id != reply_msg.from_user.id:
                        try:
                            await event.answer(
                                "❌ Only the user who ran this command can use these buttons!",
                                show_alert=True
                            )
                        except Exception:
                            pass
                        return
        return await handler(event, data)

class DbSessionMiddleware:
    async def __call__(self, handler, event, data):
        from aiogram.types import Message, CallbackQuery
        if isinstance(event, Message):
            logging.getLogger(__name__).info(f"Incoming Message: '{event.text}' from chat {event.chat.id} type {event.chat.type}")
        elif isinstance(event, CallbackQuery):
            logging.getLogger(__name__).info(f"Incoming CallbackQuery: '{event.data}'")
        async with AsyncSessionLocal() as session:
            data["db"] = session
            return await handler(event, data)

# In-memory cache for join status checks to avoid hitting Telegram API rate limits and causing lag
_join_check_cache = {}

class JoinCheckMiddleware:
    async def _check_chat_member(self, bot, chat_id, user_id: int) -> bool:
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status in ["member", "administrator", "creator"]
        except Exception as e:
            err = str(e).lower()
            if "user not found" in err or "participant_id_invalid" in err:
                return False
            # If bot cannot query a chat (e.g. not admin there), don't hard-lock users
            return True

    async def __call__(self, handler, event, data):
        from aiogram.types import Message, CallbackQuery
        from database.models import User
        import time

        user_id = None
        is_private_start = False
        if isinstance(event, Message):
            if not event.from_user or event.from_user.is_bot:
                return await handler(event, data)

            text = (event.text or event.caption or "").strip()
            if not text.startswith("/"):
                return await handler(event, data)

            if text.startswith("/start") and event.chat.type == "private":
                is_private_start = True

            user_id = event.from_user.id
        elif isinstance(event, CallbackQuery):
            if not event.from_user or event.from_user.is_bot:
                return await handler(event, data)
            if event.data and event.data == "dm_home":
                return await handler(event, data)
            user_id = event.from_user.id

        if user_id:
            if config.ADMIN_IDS and user_id in config.ADMIN_IDS:
                return await handler(event, data)

            current_time = time.time()
            if user_id in _join_check_cache:
                cached_time, cached_ok = _join_check_cache[user_id]
                expiry = 180 if cached_ok else 5
                if current_time - cached_time < expiry and cached_ok:
                    return await handler(event, data)

            # 1. Check if user has started the bot in DM
            started_dm = False
            db = data.get("db")
            if db is not None:
                try:
                    u = await db.get(User, user_id)
                    if is_private_start:
                        if u is None:
                            u = User(
                                user_id=user_id,
                                username=event.from_user.username,
                                first_name=event.from_user.first_name or "Trainer",
                                coins=500,
                                has_started_dm=True,
                            )
                            db.add(u)
                            await db.commit()
                        elif not getattr(u, "has_started_dm", False):
                            u.has_started_dm = True
                            await db.commit()
                        started_dm = True
                    else:
                        started_dm = bool(u and getattr(u, "has_started_dm", False))
                except Exception:
                    started_dm = True
            else:
                started_dm = True

            # 2. Check Official Channel & Official Group Chat membership
            joined_channel = await self._check_chat_member(event.bot, config.OFFICIAL_CHANNEL_ID, user_id)
            joined_group = await self._check_chat_member(event.bot, config.OFFICIAL_GROUP_ID, user_id)

            all_ok = started_dm and joined_channel and joined_group
            _join_check_cache[user_id] = (current_time, all_ok)
            if all_ok:
                return await handler(event, data)

            return await self._send_denied_response(
                event,
                started_dm=started_dm,
                joined_channel=joined_channel,
                joined_group=joined_group,
            )
        return await handler(event, data)

    async def _send_denied_response(self, event, started_dm: bool = False, joined_channel: bool = False, joined_group: bool = False):
        from aiogram.types import CallbackQuery, InlineKeyboardButton
        from aiogram.utils.keyboard import InlineKeyboardBuilder
        from utils.emojis import get_plain_emoji
        from utils.formatters import format_blockquote

        bot_username = "AniVerse1bot"
        try:
            me = await event.bot.get_me()
            if me and me.username:
                bot_username = me.username
        except Exception:
            pass

        dm_icon = "✅" if started_dm else "❌"
        ch_icon = "✅" if joined_channel else "❌"
        gc_icon = "✅" if joined_group else "❌"

        text = (
            "🔒 <b>ACCESS RESTRICTED</b>\n\n"
            + format_blockquote(
                "Welcome! To use bot commands &amp; play games, you must complete all <b>3 steps</b> below:\n\n"
                f"{dm_icon} <b>1. Start the Bot in DM</b>\n"
                "   <i>Required for all new players &amp; existing players who haven't started DM yet.</i>\n"
                f"{gc_icon} <b>2. Join Official Group Chat</b> (@AniVerseUnion)\n"
                f"{ch_icon} <b>3. Join Official Updates Channel</b> (@aniverseupdate)\n\n"
                "👇 <i>Tap the buttons below to complete the missing steps, then try your command again!</i>"
            )
        )
        builder = InlineKeyboardBuilder()
        if not started_dm:
            builder.row(InlineKeyboardButton(text="🤖 Start Bot in DM", url=f"https://t.me/{bot_username}?start=start"))
        row_links = []
        if not joined_group:
            row_links.append(InlineKeyboardButton(text="💬 Join Official Group", url=config.OFFICIAL_GROUP_LINK))
        if not joined_channel:
            row_links.append(InlineKeyboardButton(text="📢 Join Updates Channel", url=config.OFFICIAL_CHANNEL_LINK))
        if row_links:
            builder.row(*row_links)

        if isinstance(event, CallbackQuery):
            builder.row(InlineKeyboardButton(text="🔄 Try Again", callback_data="dm_home"))
            try:
                await event.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
            except Exception:
                pass
            try:
                await event.answer(
                    f"{get_plain_emoji('warning')} Please start the bot in DM and join our Channel & Group first!",
                    show_alert=True
                )
            except Exception:
                pass
        else:
            try:
                await event.reply(text, reply_markup=builder.as_markup(), parse_mode="HTML")
            except Exception:
                pass
        return None

# Combined Web App server running on Render's single dynamic port
async def start_health_server():
    app = web.Application()
    
    # 1. Render Health Check Endpoint
    async def health_check(request):
        return web.Response(text="OK", status=200)
    app.router.add_get("/", health_check)
    app.router.add_get("/health", health_check)
    
    # 2. Live Logs Diagnostic Route
    async def view_logs(request):
        log_text = "\n".join(log_buffer)
        return web.Response(text=log_text, content_type="text/plain")
    app.router.add_get("/logs", view_logs)
    
    # 3. REST API Endpoints for Telegram Mini App
    from handlers.api import get_user_profile_api, post_game_reward_api
    app.router.add_get("/api/profile/{user_id}", get_user_profile_api)
    app.router.add_post("/api/games/reward", post_game_reward_api)
    
    runner = web.AppRunner(app)
    await runner.setup()
    
    # Bind to Render's single dynamic PORT (falls back to 8080 locally)
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Consolidated API & Health Server running on port {port}...")

async def sync_bot_admins(bot=None):
    """Ensure DEFAULT_BOT_ADMINS are seeded and fetch their real Telegram username/first_name when bot is available."""
    try:
        async with AsyncSessionLocal() as session:
            for admin_id, admin_info in config.DEFAULT_BOT_ADMINS.items():
                target_username = admin_info.get("username", "").lstrip("@").strip()
                role = admin_info.get("role", "snradmin")
                first_name = admin_info.get("first_name", "") or f"Admin {admin_id}"

                real_username = None
                real_first_name = None
                if bot is not None:
                    try:
                        tg_chat = await bot.get_chat(admin_id)
                        real_username = tg_chat.username or None
                        real_first_name = tg_chat.first_name or None
                    except Exception:
                        pass

                resolved_username = real_username if bot is not None else (target_username or None)
                resolved_first_name = real_first_name or first_name

                if resolved_username:
                    stmt_old = select(User).where(
                        func.lower(User.username) == resolved_username.lower(),
                        User.user_id != admin_id
                    )
                    res_old = await session.execute(stmt_old)
                    for old_u in res_old.scalars().all():
                        logger.info(f"Purging old/deleted user {old_u.user_id} with username @{old_u.username} from admin rights...")
                        await session.execute(delete(BotAdmin).where(BotAdmin.user_id == old_u.user_id))
                        old_u.username = None

                # Seed/Upsert User record
                stmt_u = select(User).where(User.user_id == admin_id)
                res_u = await session.execute(stmt_u)
                existing_u = res_u.scalar_one_or_none()
                if not existing_u:
                    existing_u = User(
                        user_id=admin_id,
                        username=resolved_username,
                        first_name=resolved_first_name
                    )
                    session.add(existing_u)
                else:
                    # Clean up legacy placeholder username if still present
                    if existing_u.username == "AniVerse_Admin":
                        existing_u.username = real_username
                    if existing_u.first_name == "AniVerse Developer" and real_first_name:
                        existing_u.first_name = real_first_name
                    if real_username:
                        existing_u.username = real_username
                    elif target_username and existing_u.username != target_username:
                        existing_u.username = target_username
                    if real_first_name:
                        existing_u.first_name = real_first_name
                    elif first_name and not existing_u.first_name:
                        existing_u.first_name = first_name

                # Seed/Upsert BotAdmin record
                stmt_ba = select(BotAdmin).where(BotAdmin.user_id == admin_id)
                res_ba = await session.execute(stmt_ba)
                existing_ba = res_ba.scalar_one_or_none()
                if not existing_ba:
                    session.add(BotAdmin(user_id=admin_id, role=role))
                else:
                    existing_ba.role = role

            await session.commit()
            logger.info("Bot admin synchronization completed successfully.")
    except Exception as e:
        logger.error(f"Failed to synchronize bot admins: {e}")

async def main():
    await init_db()
    await sync_bot_admins()
    
    # Complete cleanup of the Video rarity
    try:
        from sqlalchemy import text
        async with AsyncSessionLocal() as session:
            # 1. Delete all characters that belong to the 'Video' rarity
            await session.execute(text("DELETE FROM characters WHERE rarity = 'Video'"))
            # 2. Delete the Video rarity from rarity types table
            await session.execute(text("DELETE FROM rarity_types WHERE name = 'Video'"))
            await session.commit()
        logger.info("Successfully cleaned up Video rarity from database.")
    except Exception as e:
        logger.error(f"Failed to perform Video rarity database cleanup: {e}")

    await seed_characters()
    
    # Pre-populate custom rarities
    from utils.formatters import RARITY_CACHE
    try:
        async with AsyncSessionLocal() as session:
            # Seed default rarities if none exist
            rarity_check = await session.execute(select(RarityType))
            if not rarity_check.scalars().all():
                logger.info("Initializing default rarities in database...")
                defaults = [
                    ("Common", "⚪", 70, "Gray", True, True, 70),
                    ("Rare", "🔵", 18, "Blue", True, True, 18),
                    ("Epic", "🟣", 9, "Purple", True, True, 9),
                    ("Legendary", "🟡", 3, "Gold", True, True, 3)
                ]
                for name, emoji, weight, color, spawn, claim, c_weight in defaults:
                    new_r = RarityType(
                        name=name, emoji=emoji, weight=weight, color=color,
                        spawn_enabled=spawn, claim_enabled=claim, claim_weight=c_weight
                    )
                    session.add(new_r)
                await session.commit()

            res = await session.execute(select(RarityType))
            rarities = res.scalars().all()
            for r in rarities:
                RARITY_CACHE[r.name.title()] = {"emoji": r.emoji}
        logger.info(f"Loaded {len(rarities)} custom rarities into cache.")
    except Exception as e:
        logger.error(f"Failed to pre-populate custom rarities: {e}")

    # Load centralized bot emojis & cover media
    from utils.emojis import load_emojis
    from utils.settings import load_cover_media_from_db
    try:
        async with AsyncSessionLocal() as session:
            await load_emojis(session)
            await load_cover_media_from_db(session)
        logger.info("Loaded custom bot emojis and cover media into cache.")
    except Exception as e:
        logger.error(f"Failed to load custom bot emojis (falling back to unicode defaults): {e}")

    bot = Bot(token=config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await sync_bot_admins(bot)
    
    # Patch bot session for automatic premium emoji rendering & fallback recovery
    from utils.emoji_patch import patch_bot_emojis
    patch_bot_emojis(bot)

    dp = Dispatcher()

    # Set bot commands in Telegram menu
    commands = [
        BotCommand(command="start", description="✨ Welcome & Main Menu Hub"),
        BotCommand(command="ping", description="⚡ Check bot ping & uptime"),
        BotCommand(command="help", description="📖 Guide & Help Center"),
        BotCommand(command="profile", description="👤 View trainer profile card"),
        BotCommand(command="harem", description="🎒 View your character collection"),
        BotCommand(command="leaderboard", description="🏆 Global trainer rankings"),
        BotCommand(command="check", description="🔍 Check character details & owners"),
        BotCommand(command="cid", description="🆔 View character variants by ID"),
        BotCommand(command="search", description="🔎 Search characters by name"),
        BotCommand(command="anime", description="📺 Filter characters by anime title"),
        BotCommand(command="claim", description="🎁 Claim a free daily character"),
        BotCommand(command="vipclaim", description="👑 VIP daily Amv & Expensive summon"),
        BotCommand(command="vipshop", description="👑 Exclusive daily VIP character shop"),
        BotCommand(command="vipplan", description="👑 View VIP membership plans & status"),
        BotCommand(command="daily", description="🔥 Claim your daily streak reward"),
        BotCommand(command="weekly", description="🎁 Claim your weekly bonus reward"),
        BotCommand(command="monthly", description="💎 Claim your monthly mega reward"),
        BotCommand(command="yearly", description="👑 Claim your yearly grand reward"),
        BotCommand(command="guess", description="🎯 Catch wild character / start guessing"),
        BotCommand(command="rob", description="🥷 Steal coins from another user"),
        BotCommand(command="broadcast", description="📢 Send a global message (Owner only)"),
        BotCommand(command="spawnsettings", description="⚙️ View group spawn configuration"),
        BotCommand(command="setspawn", description="⚙️ Set group spawn threshold (Bot Admin)"),
        BotCommand(command="togglespawn", description="⚡ Toggle wild character spawns (Bot Admin)"),
        BotCommand(command="games", description="🎮 Open Arcade Games Center"),
        BotCommand(command="winter", description="❄️ Winter Frostfall Festival Hub"),
        BotCommand(command="winterclaim", description="❄️ Claim a free daily Winter character"),
        BotCommand(command="advent", description="📅 Claim 25-Day Advent Calendar gift"),
        BotCommand(command="winterquests", description="📋 Daily Winter Quests & Mystery Box"),
        BotCommand(command="snowball", description="☃️ Throw a snowball in chat"),
        BotCommand(command="boss", description="🐉 Check & raid the Winter World Boss"),
        BotCommand(command="santa", description="🎅 Send a Secret Santa gift"),
        BotCommand(command="wintershop", description="🛍️ Spend Snowflakes in Winter Shop"),
        BotCommand(command="wintertop", description="🏆 Winter Event Leaderboards"),
        BotCommand(command="vipwinter", description="👑 Claim daily VIP Winter Gift"),
        BotCommand(command="mines", description="💣 Start a 5x5 Mines game"),
        BotCommand(command="endmines", description="🛑 Quit active Mines game"),
        BotCommand(command="spin", description="🌀 Spin the Lucky Wheel (3x daily)"),
        BotCommand(command="coinflip", description="🪙 Play coinflip bet (2x daily)"),
        BotCommand(command="dice", description="🎲 Play animated dice roll (2x daily)"),
        BotCommand(command="dart", description="🎯 Play animated dart throw (2x daily)"),
        BotCommand(command="trivia", description="🧠 Play anime quiz trivia"),
        BotCommand(command="scramble", description="🧩 Play word scramble puzzle"),
        BotCommand(command="wordguess", description="🔤 Play 3/4/5-letter WordGuess (Unlimited)"),
        BotCommand(command="bounty", description="📜 Wanted Character Bounty Board"),
        BotCommand(command="achievements", description="🏅 View achievements & milestone rewards"),
        BotCommand(command="sets", description="📚 Track Anime Set completion & claim bonuses"),
        BotCommand(command="market", description="📈 Live Character Market & Hot Rarity"),
        BotCommand(command="sell", description="💰 Quick-sell characters or dupes for Gold"),
        BotCommand(command="nameguess", description="💡 Start manual character guessing game"),
        BotCommand(command="togglenameguess", description="🔁 Toggle auto-guessing (Bot Admin)"),
        BotCommand(command="pay", description="💸 Pay coins to another trainer"),
        BotCommand(command="balance", description="🪙 Check your coin balance"),
        BotCommand(command="chk", description="💳 Quick balance check"),
        BotCommand(command="gift", description="🎁 Gift a character to another trainer"),
        BotCommand(command="hug", description="🫂 Give someone a warm anime hug"),
        BotCommand(command="kiss", description="💋 Send a cute anime kiss"),
        BotCommand(command="pat", description="🐱 Pat someone gently on the head"),
        BotCommand(command="slap", description="👋 Anime slap reaction"),
        BotCommand(command="cuddle", description="🤍 Cuddle warmly with someone"),
        BotCommand(command="give", description="👑 Grant character or coins (Owner only)"),
        BotCommand(command="addallchars", description="👑 Give all characters to user (Creator only)"),
        BotCommand(command="shop", description="🛒 Shop profile themes & items"),
        BotCommand(command="addchar", description="➕ Add new character (Admin only)"),
        BotCommand(command="editchar", description="✏️ Edit character details (Admin only)"),
        BotCommand(command="renameall", description="🔄 Rename all chars with same name (Admin)"),
        BotCommand(command="deletechar", description="🗑️ Delete character (Owner only)"),
        BotCommand(command="setimg", description="🖼️ Update character media (Admin only)"),
        BotCommand(command="setcover", description="🖼️ Set bot cover banners (Owner only)"),
        BotCommand(command="spawn", description="💥 Force spawn wild character (Admin)"),
        BotCommand(command="transfersnatches", description="🔄 Transfer all snatches between users (Admin)"),
        BotCommand(command="stats", description="📊 View bot database statistics (Owner)"),
        BotCommand(command="addrarity", description="✨ Add custom rarity tier (Owner only)"),
        BotCommand(command="delrarity", description="🗑️ Delete custom rarity tier (Owner only)"),
        BotCommand(command="editrarityemoji", description="🎨 Edit custom rarity emoji (Owner only)"),
        BotCommand(command="addtochance", description="🎯 Add rarity to spawn pool (Admin)"),
        BotCommand(command="removefromchance", description="🚫 Remove rarity from spawn pool (Admin)"),
        BotCommand(command="addtoclaim", description="➕ Add rarity to claim pool (Admin)"),
        BotCommand(command="removefromclaim", description="➖ Remove rarity from claim pool (Admin)"),
        BotCommand(command="promote", description="⭐ Promote user to admin (Owner only)"),
        BotCommand(command="demote", description="🔻 Demote user from admin (Owner only)"),
        BotCommand(command="adminlist", description="📋 List bot admin staff"),
        BotCommand(command="toggleemojis", description="✨ Toggle Telegram Premium Emojis (Admin)"),
        BotCommand(command="getemoji", description="🔍 Check emoji key name & active ID (Admin)"),
        BotCommand(command="mapemoji", description="🎨 Direct update/map a custom Telegram emoji (Admin)"),
        BotCommand(command="setemojiid", description="🆔 Set premium emoji by numeric ID (Admin)"),
        BotCommand(command="emojiaudit", description="📋 Show full emoji coverage report (Admin)"),
        BotCommand(command="listmapped", description="📝 List all saved emoji mappings (Admin)"),
        BotCommand(command="delmapped", description="🗑️ Delete a saved emoji mapping (Owner)"),
        BotCommand(command="ownerhelp", description="👑 View owner command guide (Owner only)")
    ]
    try:
        await bot.set_my_commands(commands)
        logger.info("Bot commands registered successfully in Telegram menu.")
    except Exception as e:
        logger.error(f"Failed to register bot commands: {e}")

    command_prefix_middleware = CommandPrefixMiddleware()
    dp.message.outer_middleware(command_prefix_middleware)

    db_middleware = DbSessionMiddleware()
    join_middleware = JoinCheckMiddleware()
    dp.message.middleware(db_middleware)
    dp.message.middleware(join_middleware)
    dp.callback_query.middleware(db_middleware)
    dp.callback_query.middleware(join_middleware)
    dp.callback_query.middleware(CommandOwnerMiddleware())
    
    dp.include_router(start.router)
    dp.include_router(admin.router)
    dp.include_router(profile.router)
    dp.include_router(wordguess.router)
    dp.include_router(catch.router)
    dp.include_router(shop.router)
    dp.include_router(games.router)
    dp.include_router(trade.router)
    dp.include_router(xo.router)
    dp.include_router(inline_query.router)
    dp.include_router(redeem.router)
    dp.include_router(auction.router)
    dp.include_router(social.router)
    dp.include_router(winter_event.router)
    dp.include_router(bounty.router)
    dp.include_router(achievements.router)
    dp.include_router(sets.router)
    dp.include_router(market.router)

    # background tasks
    async def auction_background_loop():
        from handlers.auction import process_auctions_tick
        while True:
            try:
                await process_auctions_tick(bot)
            except Exception as e:
                logger.error(f"Error in auction tick: {e}")
            await asyncio.sleep(5)
    asyncio.create_task(auction_background_loop())

    # Start consolidated Health & API Web Server
    await start_health_server()

    # Keep-alive self-ping for Render Free Tier (prevents 15-min idle sleep / 503)
    async def keep_alive_loop():
        import aiohttp
        target_url = (os.getenv("KEEP_ALIVE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
        if not target_url:
            return
        health_url = f"{target_url}/health"
        logger.info(f"Keep-alive loop active, pinging {health_url} every 10 minutes.")
        await asyncio.sleep(60)
        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(health_url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                        logger.debug(f"Keep-alive ping {health_url} -> {resp.status}")
            except Exception as ex:
                logger.warning(f"Keep-alive ping failed: {ex}")
            await asyncio.sleep(600)

    asyncio.create_task(keep_alive_loop())

    # Resume active auto-nameguess loops in the background on startup
    async def resume_auto_nameguess_loops():
        from handlers.catch import start_nameguess_game, active_games
        
        await asyncio.sleep(5) # Wait for bot polling to initialize
        logger.info("Checking for active auto nameguess loops to resume...")
        try:
            async with AsyncSessionLocal() as session:
                stmt = select(GroupSettings).where(GroupSettings.auto_nameguess_enabled == True)
                res = await session.execute(stmt)
                settings_list = res.scalars().all()
                for setting in settings_list:
                    chat_id = setting.chat_id
                    if chat_id not in active_games:
                        logger.info(f"Resuming Auto Nameguess loop for chat {chat_id}...")
                        try:
                            # Start loop with is_auto=True
                            await start_nameguess_game(chat_id, session, bot, is_auto=True)
                        except Exception as ex:
                            logger.error(f"Error resuming auto nameguess for chat {chat_id}: {ex}")
        except Exception as ex:
            logger.error(f"Error in resume_auto_nameguess_loops startup task: {ex}")

    asyncio.create_task(resume_auto_nameguess_loops())

    logger.info("AniVerse Anime Collection Bot started successfully!")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
