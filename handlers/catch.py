from utils.emojis import get_emoji, get_plain_emoji
import random
import time
import datetime
import asyncio
import logging
import traceback
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, update
from sqlalchemy.orm import joinedload
import config
from database.models import User, Character, UserCharacter, GroupSettings, RarityType, BotAdmin, ActiveSpawn, BotSetting
from utils.formatters import format_blockquote, get_rarity_emoji, escape_html
from utils.settings import get_global_spawn_threshold, set_global_spawn_threshold
from handlers.start import get_or_create_user

router = Router()
logger = logging.getLogger(__name__)

character_cache = {}
active_games = {} # chat_id -> dict with game details
spawn_hint_buyers = {} # spawn_id -> set of user_ids who unlocked the hint
SPAWN_HINT_COST = 5000

def schedule_message_deletion(bot, chat_id: int, message_id: int, delay: int = 120):
    """Schedules background auto-deletion of a Telegram message after `delay` seconds."""
    async def _delete():
        await asyncio.sleep(delay)
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception:
            pass
    asyncio.create_task(_delete())

async def get_random_character(db: AsyncSession, custom_rarity: str = None) -> Character:
    """Dynamically selects a character from the database weighted by spawn-enabled rarities."""
    stmt = select(Character)
    res = await db.execute(stmt)
    characters = res.scalars().all()
    if not characters:
        return None

    if custom_rarity:
        selected_rarity = custom_rarity.title()
    else:
        # Base allowed spawn rarities & weights from config.RARITY_CONFIG
        weights_map = {r_name.title(): info["weight"] for r_name, info in config.RARITY_CONFIG.items()}
        enabled_spawn_rarities = set(weights_map.keys())

        # Query custom rarities from DB RarityType table
        db_rar_stmt = select(RarityType)
        db_rarities = (await db.execute(db_rar_stmt)).scalars().all()
        
        for dr in db_rarities:
            if dr.spawn_enabled:
                weights_map[dr.name.title()] = dr.weight
                enabled_spawn_rarities.add(dr.name.title())
            else:
                # Explicitly disabled in DB
                weights_map.pop(dr.name.title(), None)
                enabled_spawn_rarities.discard(dr.name.title())

        # Only select from character rarities present in database that are explicitly enabled
        available_rarities = [
            r for r in set(c.rarity.title() for c in characters if c.rarity)
            if r in enabled_spawn_rarities and weights_map.get(r, 0) > 0
        ]

        if not available_rarities:
            available_rarities = list(enabled_spawn_rarities)

        choices = []
        weights = []
        for r in available_rarities:
            choices.append(r)
            weights.append(weights_map[r])

        selected_rarity = random.choices(choices, weights=weights, k=1)[0]

    filtered = [c for c in characters if c.rarity and c.rarity.title() == selected_rarity]
    if not filtered:
        filtered = characters

    return random.choice(filtered)

async def spawn_character(chat_id: int, db: AsyncSession, bot, custom_rarity: str = None) -> bool:
    character = await get_random_character(db, custom_rarity)
    if not character:
        return False

    await db.execute(delete(ActiveSpawn).where(ActiveSpawn.chat_id == chat_id))
    
    active_spawn = ActiveSpawn(chat_id=chat_id, character_id=character.id)
    db.add(active_spawn)
    await db.commit()

    r_emoji = get_rarity_emoji(character.rarity)
    caption = (
        f"{get_emoji('sparkle')} <b>A WILD CHARACTER HAS APPEARED!</b>\n\n"
        + format_blockquote(
            f"{get_emoji('tv')} <b>Anime:</b> {escape_html(character.anime)}\n"
            f"{get_emoji('gem')} <b>Rarity:</b> {r_emoji} {character.rarity}\n\n"
            f"{get_emoji('target')} <b>Catch Command:</b>\n"
            f"{get_emoji('pointer')} <code>/guess &lt;name&gt;</code>"
        )
    )

    hint_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💡 Hint (5k Gold | Free VIP)", callback_data=f"spawn_hint:{chat_id}:{character.id}")]
    ])

    msg = None
    try:
        if character.image_url:
            try:
                msg = await bot.send_photo(chat_id, character.image_url, caption=caption, parse_mode="HTML", reply_markup=hint_kb)
            except Exception:
                try:
                    msg = await bot.send_video(chat_id, character.image_url, caption=caption, parse_mode="HTML", reply_markup=hint_kb)
                except Exception:
                    try:
                        msg = await bot.send_animation(chat_id, character.image_url, caption=caption, parse_mode="HTML", reply_markup=hint_kb)
                    except Exception:
                        msg = await bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=hint_kb)
        else:
            msg = await bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=hint_kb)
        
        if msg:
            active_spawn.message_id = msg.message_id
            await db.commit()
    except Exception:
        pass
    return True

def is_official_group(chat_id: int) -> bool:
    """Checks if the given chat is the official AniVerse group/community."""
    official_id = getattr(config, "OFFICIAL_CHAT_ID", None)
    if not official_id:
        return False
    try:
        return int(chat_id) == int(official_id)
    except (ValueError, TypeError):
        return False

async def get_db_global_spawn_threshold(db: AsyncSession) -> int:
    """Gets the global spawn threshold from database, falling back to settings.json or config default."""
    try:
        stmt = select(BotSetting).where(BotSetting.key == "group_spawn_threshold")
        res = await db.execute(stmt)
        setting = res.scalar_one_or_none()
        if setting and setting.value and setting.value.isdigit():
            return int(setting.value)
    except Exception:
        pass
    return get_global_spawn_threshold()

async def set_db_global_spawn_threshold(db: AsyncSession, val: int):
    """Persists the global spawn threshold in bot_settings DB table and settings.json."""
    try:
        set_global_spawn_threshold(val)
        stmt = select(BotSetting).where(BotSetting.key == "group_spawn_threshold")
        res = await db.execute(stmt)
        setting = res.scalar_one_or_none()
        if setting:
            setting.value = str(val)
            setting.updated_at = datetime.datetime.utcnow()
        else:
            setting = BotSetting(key="group_spawn_threshold", value=str(val))
            db.add(setting)
        await db.commit()
    except Exception as e:
        logger.error(f"Error persisting global spawn threshold: {e}")

async def get_default_spawn_threshold(chat_id: int, db: AsyncSession = None) -> int:
    """Returns official group threshold for official group, or current global threshold for external groups."""
    if is_official_group(chat_id):
        return getattr(config, "OFFICIAL_GROUP_SPAWN_THRESHOLD", 10)
    if db:
        return await get_db_global_spawn_threshold(db)
    return get_global_spawn_threshold()

async def get_or_create_group_settings(chat_id: int, db: AsyncSession) -> GroupSettings:
    """Fetches group settings or initializes them with current default threshold."""
    stmt = select(GroupSettings).where(GroupSettings.chat_id == chat_id)
    res = await db.execute(stmt)
    settings = res.scalar_one_or_none()
    if not settings:
        thresh = await get_default_spawn_threshold(chat_id, db)
        settings = GroupSettings(
            chat_id=chat_id,
            spawn_threshold=thresh,
            message_counter=0,
            spawns_enabled=True,
            auto_nameguess_enabled=False
        )
        db.add(settings)
        await db.commit()
    return settings

async def is_bot_admin(event, db: AsyncSession) -> bool:
    """Strictly checks if user is a bot owner or bot admin (NOT a regular group admin)."""
    try:
        from handlers.admin import is_admin, is_admin_id
        if isinstance(event, Message):
            return await is_admin(event, db)
        user_id = event.from_user.id if event.from_user else None
        if not user_id:
            return False
        return await is_admin_id(user_id, db)
    except Exception as e:
        logger.error(f"Error checking bot admin status: {e}")
        return False

# Backward-compatibility alias
is_admin_or_owner = is_bot_admin

def generate_vowel_hint(name: str) -> str:
    from utils.formatters import get_clean_name
    clean = get_clean_name(name)
    hint_chars = []
    for char in clean:
        if char.lower() in "aeiou":
            hint_chars.append("_")
        else:
            hint_chars.append(char)
    return " ".join(hint_chars)

async def cleanup_game_messages(chat_id: int, bot_obj, game_state: dict):
    # Delete main game card image message
    msg_id = game_state.get("msg_id")
    if msg_id:
        try:
            await bot_obj.delete_message(chat_id, msg_id)
        except Exception as e:
            logger.debug(f"Failed to delete game card message: {e}")

    # Delete all hint messages
    for hint_id in game_state.get("hint_msg_ids", []):
        try:
            await bot_obj.delete_message(chat_id, hint_id)
        except Exception as e:
            logger.debug(f"Failed to delete hint message: {e}")

async def start_nameguess_game(chat_id: int, db: AsyncSession, bot, is_auto: bool = False, reward: int = 150):
    if is_auto:
        reward = random.randint(100, 200)

    character = await get_random_character(db)
    if not character:
        return

    # Inline Keyboard
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="🔍 Hint", callback_data=f"ng_hint:{chat_id}"),
        InlineKeyboardButton(text="🚫 Stop Game", callback_data=f"ng_stop:{chat_id}")
    )

    caption = (
        "🧠 <b>Guess The Character!</b>\n"
        "───────────────\n"
        "💭 Think you know this character?\n"
        "⌛ You have 120 seconds!\n"
        f"{get_emoji('coin')} Reward: <b>{reward}</b> coins"
    )

    msg = None
    try:
        if character.image_url:
            try:
                msg = await bot.send_photo(chat_id, character.image_url, caption=caption, parse_mode="HTML", reply_markup=builder.as_markup())
            except Exception:
                try:
                    msg = await bot.send_video(chat_id, character.image_url, caption=caption, parse_mode="HTML", reply_markup=builder.as_markup())
                except Exception:
                    try:
                        msg = await bot.send_animation(chat_id, character.image_url, caption=caption, parse_mode="HTML", reply_markup=builder.as_markup())
                    except Exception:
                        msg = await bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=builder.as_markup())
        else:
            msg = await bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=builder.as_markup())
    except Exception as e:
        logger.error(f"Failed to spawn nameguess character: {e}")
        raise e

    # Timeout timer task (120 seconds)
    async def game_timeout_timer(timeout_chat_id, char_name, bot_obj):
        await asyncio.sleep(120)
        if timeout_chat_id in active_games:
            game = active_games.pop(timeout_chat_id, None)
            
            # Clean up old game images/hints
            await cleanup_game_messages(timeout_chat_id, bot_obj, game)

            timeout_text = (
                "⏳ <b>Time is up!</b> No one guessed the character in time.\n"
                f"💡 Correct Answer: <b>{escape_html(char_name)}</b>"
            )
            try:
                t_msg = await bot_obj.send_message(timeout_chat_id, timeout_text, parse_mode="HTML")
                schedule_message_deletion(bot_obj, timeout_chat_id, t_msg.message_id, 120)
            except Exception:
                pass
            
            # Start next auto game if enabled
            if is_auto:
                await asyncio.sleep(2)
                from database.database import AsyncSessionLocal
                async with AsyncSessionLocal() as session:
                    settings_stmt = select(GroupSettings).where(GroupSettings.chat_id == timeout_chat_id)
                    settings_res = await session.execute(settings_stmt)
                    settings = settings_res.scalar_one_or_none()
                    if settings and settings.auto_nameguess_enabled:
                        await start_nameguess_game(timeout_chat_id, session, bot_obj, is_auto=True)

    timer_task = asyncio.create_task(game_timeout_timer(chat_id, character.name, bot))

    active_games[chat_id] = {
        "character_id": character.id,
        "character_name": character.name,
        "reward": reward,
        "hint_requested": False,
        "is_auto": is_auto,
        "timer_task": timer_task,
        "msg_id": msg.message_id if msg else None,
        "hint_msg_ids": []
    }

# ----------------------------------------------------
# COMMAND HANDLERS
# ----------------------------------------------------

@router.message(Command("nameguess"))
async def cmd_nameguess(message: Message, db: AsyncSession, bot):
    try:
        chat_id = message.chat.id
        if message.chat.type not in ("group", "supergroup"):
            await message.reply(f"{get_emoji('warning')} This command can only be used inside group chats.")
            return

        if chat_id in active_games:
            await message.reply(f"{get_emoji('warning')} There is already an active Nameguess game in this chat! Solve that one first.")
            return

        await start_nameguess_game(chat_id, db, bot, is_auto=False, reward=150)
    except Exception as e:
        tb = traceback.format_exc()
        if len(tb) > 3000:
            tb = tb[:3000] + "\n...(truncated)..."
        error_msg = f"{get_emoji('error')} <b>Error in nameguess command:</b>\n<code>{escape_html(str(e))}</code>\n\n<b>Traceback:</b>\n<code>{escape_html(tb)}</code>"
        await message.reply(error_msg, parse_mode="HTML")

@router.message(Command("togglenameguess"))
async def cmd_togglenameguess(message: Message, db: AsyncSession, bot):
    try:
        if message.chat.type not in ("group", "supergroup"):
            await message.reply(f"{get_emoji('warning')} This command can only be used inside group chats.")
            return

        if not await is_bot_admin(message, db):
            await message.reply(f"{get_emoji('no_entry')} Only authorized bot admins can toggle bot settings.")
            return

        chat_id = message.chat.id
        settings = await get_or_create_group_settings(chat_id, db)

        settings.auto_nameguess_enabled = not settings.auto_nameguess_enabled
        await db.commit()

        status = "ENABLED 🟢" if settings.auto_nameguess_enabled else "DISABLED 🔴"
        await message.reply(f"{get_emoji('info')} <b>Auto Nameguess</b> is now <b>{status}</b> in this group chat.", parse_mode="HTML")

        if settings.auto_nameguess_enabled:
            if chat_id not in active_games:
                await start_nameguess_game(chat_id, db, bot, is_auto=True)
        else:
            if chat_id in active_games:
                game = active_games.pop(chat_id)
                if game.get("timer_task"):
                    game["timer_task"].cancel()
                # Cleanup messages
                await cleanup_game_messages(chat_id, bot, game)
                await message.reply("🛑 Active auto game stopped because Auto Nameguess was toggled OFF.")
    except Exception as e:
        tb = traceback.format_exc()
        if len(tb) > 3000:
            tb = tb[:3000] + "\n...(truncated)..."
        error_msg = f"{get_emoji('error')} <b>Error in togglenameguess command:</b>\n<code>{escape_html(str(e))}</code>\n\n<b>Traceback:</b>\n<code>{escape_html(tb)}</code>"
        await message.reply(error_msg, parse_mode="HTML")
# ----------------------------------------------------
# CALLBACK HANDLERS
# ----------------------------------------------------

@router.callback_query(F.data.startswith("spawn_hint:"))
async def cb_spawn_hint(callback: CallbackQuery, db: AsyncSession):
    """Handles paid hint button on wild character spawns (5,000 Gold per unlock)."""
    try:
        parts = callback.data.split(":")
        chat_id = int(parts[1])
        char_id = int(parts[2])

        spawn_stmt = (
            select(ActiveSpawn)
            .options(joinedload(ActiveSpawn.character))
            .where(ActiveSpawn.chat_id == chat_id)
        )
        spawn_res = await db.execute(spawn_stmt)
        spawn = spawn_res.scalar_one_or_none()

        if not spawn or spawn.character_id != char_id:
            await callback.answer(
                f"{get_plain_emoji('error')} This character has already been caught or expired!",
                show_alert=True
            )
            return

        character = spawn.character
        if not character:
            c_res = await db.execute(select(Character).where(Character.id == spawn.character_id))
            character = c_res.scalar_one_or_none()
        if not character:
            await callback.answer(
                f"{get_plain_emoji('error')} Character data not found.",
                show_alert=True
            )
            return

        full_name = character.name
        user_id = callback.from_user.id

        user = await get_or_create_user(
            db,
            user_id,
            callback.from_user.username or "",
            callback.from_user.first_name or ""
        )

        from utils.winter import is_premium_user
        if is_premium_user(user):
            await callback.answer(
                f"{get_plain_emoji('hint')} Name: {full_name}\n\n"
                f"{get_plain_emoji('crown')} Free (VIP / Staff Perk)",
                show_alert=True
            )
            return

        buyers = spawn_hint_buyers.setdefault(spawn.id, set())
        if user_id in buyers:
            await callback.answer(
                f"{get_plain_emoji('hint')} Name: {full_name}\n(Already Unlocked)",
                show_alert=True
            )
            return

        if user.coins < SPAWN_HINT_COST:
            await callback.answer(
                f"{get_plain_emoji('error')} You need {SPAWN_HINT_COST:,} Gold for a hint!\n"
                f"Your balance: {user.coins:,} Gold.",
                show_alert=True
            )
            return

        user.coins -= SPAWN_HINT_COST
        await db.commit()
        buyers.add(user_id)

        await callback.answer(
            f"{get_plain_emoji('hint')} Name: {full_name}\n\n"
            f"{get_plain_emoji('coin')} Charged: {SPAWN_HINT_COST:,} Gold\n"
            f"Remaining: {user.coins:,} Gold",
            show_alert=True
        )
    except Exception as e:
        logger.error(f"Error in spawn hint callback: {e}", exc_info=True)
        try:
            await callback.answer(f"{get_plain_emoji('error')} Could not load hint.", show_alert=True)
        except Exception:
            pass

@router.callback_query(F.data.startswith("ng_hint:"))
async def cb_nameguess_hint(callback: CallbackQuery, db: AsyncSession):
    try:
        chat_id = int(callback.data.split(":")[1])

        if chat_id not in active_games:
            await callback.answer(f"{get_plain_emoji('error')} There is no active game running here.", show_alert=True)
            return

        game = active_games[chat_id]
        if game.get("hint_requested"):
            await callback.answer(f"{get_plain_emoji('warning')} Hint has already been requested once for this game!", show_alert=True)
            return

        game["hint_requested"] = True
        hint_text = generate_vowel_hint(game["character_name"])

        card = (
            "💡 <b>Nameguess Hint</b>\n"
            "───────────────\n"
            f"{get_emoji('pointer')} <code>{escape_html(hint_text)}</code>\n\n"
            "<i>Hint can only be requested once per game</i>"
        )
        hint_msg = await callback.message.reply(card, parse_mode="HTML")
        # Store hint message ID for cleanup
        game["hint_msg_ids"].append(hint_msg.message_id)
        await callback.answer("Hint revealed!")
    except Exception as e:
        logger.error(f"Error in hint callback: {e}")

@router.callback_query(F.data.startswith("ng_stop:"))
async def cb_nameguess_stop(callback: CallbackQuery, db: AsyncSession):
    try:
        chat_id = int(callback.data.split(":")[1])

        if chat_id not in active_games:
            await callback.answer(f"{get_plain_emoji('error')} There is no active game running here.", show_alert=True)
            return

        if not await is_bot_admin(callback, db):
            await callback.answer(f"{get_plain_emoji('error')} Only authorized bot admins can stop the game.", show_alert=True)
            return

        game = active_games.pop(chat_id)
        if game.get("timer_task"):
            game["timer_task"].cancel()

        # Clean up old game images/hints
        await cleanup_game_messages(chat_id, callback.bot, game)

        admin_name = callback.from_user.first_name
        stop_text = f"🛑 Nameguess game stopped by <b>{escape_html(admin_name)}</b>."
        await callback.message.reply(stop_text, parse_mode="HTML")
        await callback.answer("Game stopped!")
    except Exception as e:
        logger.error(f"Error in stop callback: {e}")

# ----------------------------------------------------
# ANSWER GUESS MONITOR & LEGACY SPAWNS (Moved to bottom)
# ----------------------------------------------------


# /guess, /catch, /snatch = WILD SPAWN CATCHING ONLY → adds character to harem
# Nameguess game (coins only) is answered via plain text in group_message_monitor
@router.message(Command("guess", "catch", "snatch"))
async def cmd_catch(message: Message, db: AsyncSession, bot):
    try:
        parts = message.text.split(maxsplit=1)
        chat_id = message.chat.id
        user_id = message.from_user.id

        # No args → just show help on how to catch
        if len(parts) < 2:
            await message.reply(
                f"{get_emoji('target')} <b>How to catch wild characters:</b>\n\n"
                "When a wild character spawns in the chat, use:\n"
                "<code>/guess &lt;character name&gt;</code>\n\n"
                "<i>💡 Tip: Any single word from the name works!\n"
                "e.g. for 'Monkey D. Luffy' → /guess luffy</i>",
                parse_mode="HTML"
            )
            return

        guess = parts[1].strip()

        # Only catch wild spawns — nameguess is a separate plain-text game
        nickname = escape_html(message.from_user.first_name if message.from_user else "Trainer")
        guess_lower = guess.strip().lower()

        spawn_stmt = select(ActiveSpawn).options(joinedload(ActiveSpawn.character)).where(ActiveSpawn.chat_id == chat_id)
        spawn_res = await db.execute(spawn_stmt)
        spawn = spawn_res.scalar_one_or_none()

        if not spawn:
            if message.chat.type == "private":
                await message.reply(f"{get_emoji('warning')} Wild characters only spawn in group chats. Keep chatting to trigger a spawn!", parse_mode="HTML")
            else:
                await message.reply(f"{get_emoji('warning')} No active wild character to catch right now! Keep chatting in group to spawn one.", parse_mode="HTML")
            return

        character = spawn.character
        if not character and spawn.character_id:
            c_res = await db.execute(select(Character).where(Character.id == spawn.character_id))
            character = c_res.scalar_one_or_none()

        if not character:
            await message.reply(f"{get_emoji('warning')} Error reading spawned character data.")
            return

        # Flexible matching logic (single word match or full match)
        from utils.formatters import get_clean_name
        actual_name_clean = get_clean_name(character.name).lower()
        actual_words = [w.strip(".,()[]&") for w in actual_name_clean.split()]
        stop_words = {"and", "the", "of", "a", "d", "d.", "v2", "&"}
        actual_words_filtered = [w for w in actual_words if w and w not in stop_words]

        guess_clean = get_clean_name(guess).lower()
        guess_words = [w.strip(".,()[]&") for w in guess_clean.split()]

        is_correct = any(gw in actual_words_filtered for gw in guess_words)
        if not is_correct and guess_clean == actual_name_clean:
            is_correct = True
        if not is_correct and guess_clean and guess_clean in actual_name_clean:
            is_correct = True

        if not is_correct:
            await message.reply(f"{get_emoji('error')} Wrong name! Try again. 💡 <i>Any word from the name works.</i>", parse_mode="HTML")
            return

        # {get_emoji('success')} Correct! Add character to harem
        user = await get_or_create_user(db, user_id,
            message.from_user.username if message.from_user else "",
            message.from_user.first_name if message.from_user else "")
        from utils.winter import award_snowflakes, get_or_create_winter_progress, is_winter_event_active, sync_daily_quest_date, is_premium_user
        is_vip = is_premium_user(user)
        coins_won = random.randint(config.CATCH_REWARD_MIN, config.CATCH_REWARD_MAX)
        if is_vip:
            coins_won *= 2
        user.coins += coins_won
        user.total_catches += 1

        snow_line = ""
        if is_winter_event_active(user_id=user_id):
            user.winter_catches = (user.winter_catches or 0) + 1
            base_snow = random.randint(config.SNOWFLAKE_CATCH_MIN, config.SNOWFLAKE_CATCH_MAX)
            if character.rarity.lower() == config.WINTER_RARITY_NAME.lower():
                base_snow += config.SNOWFLAKE_WINTER_RARITY_BONUS
            snow_won = await award_snowflakes(db, user, base_snow)
            w_prog = await get_or_create_winter_progress(db, user_id)
            sync_daily_quest_date(w_prog)
            w_prog.daily_catches = (w_prog.daily_catches or 0) + 1
            snow_line = f"\n❄️ <b>+{snow_won} Snowflakes</b> earned!"

        user_char = UserCharacter(user_id=user_id, character_id=character.id, nickname=character.name)
        db.add(user_char)

        spawn_time = spawn.spawned_at
        seconds_taken = int((time.time() - spawn_time.timestamp())) if spawn_time else 5

        spawn_hint_buyers.pop(spawn.id, None)
        await db.delete(spawn)
        await db.commit()

        from handlers.achievements import check_and_award_achievements
        newly_ach = await check_and_award_achievements(db, user)
        ach_line = "".join(f"\n🏅 <b>Unlocked:</b> {t} (+{r:,} 🪙)" for t, r in newly_ach)

        from utils.formatters import format_currency
        from handlers.profile import get_milestone_unlock_banner
        r_emoji = get_rarity_emoji(character.rarity)
        achievement_banner = get_milestone_unlock_banner(user.total_catches)
        card_text = (
            f"💥 🌟 <b>{nickname}</b> caught <b>{escape_html(character.name)}</b>!\n\n"
            + format_blockquote(
                f"{get_emoji('no_entry')} <b>NAME:</b> {escape_html(character.name)}\n"
                f"🎦 <b>ANIME:</b> {escape_html(character.anime)}\n"
                f"{r_emoji} <b>RARITY:</b> {character.rarity}\n"
                f"⏱️ <b>TIME:</b> {seconds_taken}s\n"
                f"{get_emoji('coin')} <b>+{coins_won} {config.CURRENCY_EMOJI}</b> earned!{' (2× VIP)' if is_vip else ''}"
                f"{snow_line}{ach_line}"
            )
            + achievement_banner
        )
        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text="🎒 View Harem", callback_data=f"dm_bag_{user_id}_All_1_anime"))
        catch_msg = await message.reply(card_text, parse_mode="HTML", reply_markup=builder.as_markup())
        schedule_message_deletion(bot, chat_id, catch_msg.message_id, 120)
    except Exception as e:
        logger.error(f"Error in cmd_catch command: {e}")
        await message.reply(f"{get_emoji('warning')} An error occurred while trying to catch the character.")

@router.message(Command("spawnsettings"))
async def cmd_spawnsettings(message: Message, db: AsyncSession, bot):
    if message.chat.type == "private":
        await message.reply(f"{get_emoji('warning')} This command can only be used in group chats.")
        return

    chat_id = message.chat.id
    settings = await get_or_create_group_settings(chat_id, db)

    status_emoji = f"{get_emoji('success')} Enabled" if settings.spawns_enabled else f"{get_emoji('error')} Disabled"
    is_official = is_official_group(chat_id)
    group_type = "Official Community" if is_official else "Standard Group"
    text = (
        f"⚙️ <b>Group Spawn Settings</b> ({group_type})\n\n"
        f"● <b>Spawns:</b> {status_emoji}\n"
        f"● <b>Threshold:</b> {settings.spawn_threshold} messages\n"
        f"● <b>Progress:</b> {settings.message_counter}/{settings.spawn_threshold} messages\n\n"
        f"🔒 <i>Note: Only bot admins can change spawn or bot settings.</i>"
    )
    await message.reply(text, parse_mode="HTML")

@router.message(Command("setspawn", "changetime", "spawnrate", "spawnthreshold"))
async def cmd_setspawn(message: Message, db: AsyncSession, bot):
    if not await is_bot_admin(message, db):
        await message.reply(f"{get_emoji('no_entry')} Only bot admins can change spawn or bot settings.")
        return

    parts = message.text.split()
    if len(parts) < 2:
        await message.reply(
            f"{get_emoji('warning')} <b>Format:</b>\n"
            "• <code>/setspawn &lt;threshold&gt;</code> (e.g. <code>/setspawn 50</code> — changes this group only)\n"
            "• <code>/setspawn on</code> / <code>/setspawn off</code> (toggle for this group)\n"
            "• <code>/setspawn reset</code> (resets this group to default 700)\n\n"
            "<i>Global options (Bot Admins):</i>\n"
            "• <code>/setspawn all &lt;threshold&gt;</code> (changes ALL connected groups)\n"
            "• <code>/setspawn &lt;chat_id&gt; &lt;threshold&gt;</code> (targets specific chat from DM)",
            parse_mode="HTML"
        )
        return

    official_id = getattr(config, "OFFICIAL_CHAT_ID", -1003616974453)
    target_scope = "single"  # By default, modifying in a group ONLY affects THIS group!
    target_chat_id = message.chat.id
    arg = None

    first_arg = parts[1].strip().lower()

    if first_arg in ["all", "global"]:
        target_scope = "all"
        if len(parts) < 3:
            await message.reply(f"{get_emoji('warning')} Please specify value or on/off. E.g. <code>/setspawn all 700</code> or <code>/setspawn all on</code>", parse_mode="HTML")
            return
        arg = parts[2].strip().lower()
    elif (first_arg.startswith("-") and first_arg[1:].isdigit()) or (first_arg.isdigit() and len(parts) >= 3):
        target_scope = "single"
        try:
            target_chat_id = int(first_arg)
            arg = parts[2].strip().lower()
        except ValueError:
            await message.reply(f"{get_emoji('error')} Invalid chat ID. Please specify a numeric Telegram chat ID.")
            return
    else:
        if message.chat.type == "private" and first_arg.isdigit():
            await message.reply(
                f"{get_emoji('warning')} In private chat, please specify target chat ID or <code>all</code>:\n"
                f"• <code>/setspawn all {first_arg}</code> (to update all groups)\n"
                f"• <code>/setspawn &lt;chat_id&gt; {first_arg}</code> (to update a specific group)",
                parse_mode="HTML"
            )
            return
        arg = first_arg

    # 1. Handle 'reset'
    if arg in ["reset", "default"]:
        if target_scope == "all":
            default_thresh = getattr(config, "DEFAULT_GROUP_SPAWN_THRESHOLD", 700)
            await set_db_global_spawn_threshold(db, default_thresh)
            stmt = (
                update(GroupSettings)
                .where(GroupSettings.chat_id != int(official_id))
                .values(spawn_threshold=int(default_thresh))
            )
            res = await db.execute(stmt)
            await db.commit()
            count = res.rowcount if hasattr(res, "rowcount") and res.rowcount is not None else "all"
            await message.reply(
                f"{get_emoji('success')} <b>SPAWN SETTINGS RESET!</b>\n\n"
                f"Reset spawn threshold to <b>{default_thresh} messages</b> across all <code>{count}</code> external groups!",
                parse_mode="HTML"
            )
        else:
            def_val = await get_default_spawn_threshold(target_chat_id, db)
            settings = await get_or_create_group_settings(target_chat_id, db)
            settings.spawn_threshold = def_val
            settings.message_counter = 0
            await db.commit()
            await message.reply(f"🔄 Spawn threshold has been reset to default (<b>{def_val}</b> messages) for this group only.", parse_mode="HTML")
        return

    # 2. Handle 'on' / 'off'
    if arg in ["on", "enable", "true"]:
        if target_scope == "all":
            stmt = (
                update(GroupSettings)
                .where(GroupSettings.chat_id != int(official_id))
                .values(spawns_enabled=True)
            )
            res = await db.execute(stmt)
            await db.commit()
            count = res.rowcount if hasattr(res, "rowcount") and res.rowcount is not None else "all"
            await message.reply(f"{get_emoji('success')} Wild character spawns <b>enabled</b> across all <code>{count}</code> external groups.", parse_mode="HTML")
        else:
            settings = await get_or_create_group_settings(target_chat_id, db)
            settings.spawns_enabled = True
            await db.commit()
            await message.reply(f"{get_emoji('success')} Wild character spawns have been <b>enabled</b> for this group.", parse_mode="HTML")
        return
    elif arg in ["off", "disable", "false"]:
        if target_scope == "all":
            stmt = (
                update(GroupSettings)
                .where(GroupSettings.chat_id != int(official_id))
                .values(spawns_enabled=False)
            )
            res = await db.execute(stmt)
            await db.commit()
            count = res.rowcount if hasattr(res, "rowcount") and res.rowcount is not None else "all"
            await message.reply(f"{get_emoji('error')} Wild character spawns <b>disabled</b> across all <code>{count}</code> external groups.", parse_mode="HTML")
        else:
            settings = await get_or_create_group_settings(target_chat_id, db)
            settings.spawns_enabled = False
            await db.commit()
            await message.reply(f"{get_emoji('error')} Wild character spawns have been <b>disabled</b> for this group.", parse_mode="HTML")
        return

    # 3. Handle threshold number
    if arg.isdigit():
        val = int(arg)
        if val < 5:
            await message.reply(f"{get_emoji('warning')} Minimum spawn threshold is 5 messages.")
            return

        if target_scope == "all":
            stmt = (
                update(GroupSettings)
                .where(GroupSettings.chat_id != int(official_id))
                .values(spawn_threshold=val)
            )
            res = await db.execute(stmt)
            await set_db_global_spawn_threshold(db, val)
            await db.commit()
            count = res.rowcount if hasattr(res, "rowcount") and res.rowcount is not None else "all"
            await message.reply(
                f"{get_emoji('success')} <b>ALL GROUPS UPDATED!</b>\n\n"
                f"⚙️ Spawn threshold set to <b>{val} messages</b> across all <code>{count}</code> external groups!",
                parse_mode="HTML"
            )
        else:
            # Default: update ONLY this group! Connected/other groups are NEVER modified!
            settings = await get_or_create_group_settings(target_chat_id, db)
            settings.spawn_threshold = val
            await db.commit()
            await message.reply(
                f"{get_emoji('success')} Spawn message threshold has been set to <b>{val}</b> messages for <b>this group only</b> (other groups are not affected).",
                parse_mode="HTML"
            )
    else:
        await message.reply(f"{get_emoji('warning')} Invalid argument. Use <code>on</code>, <code>off</code>, <code>reset</code>, or a number (e.g. <code>/setspawn 50</code>).", parse_mode="HTML")

@router.message(Command("togglespawn"))
async def cmd_togglespawn(message: Message, db: AsyncSession, bot):
    """Quick toggle for enabling/disabling wild character spawns in a group."""
    if message.chat.type == "private":
        await message.reply(f"{get_emoji('warning')} This command can only be used in group chats.")
        return

    if not await is_bot_admin(message, db):
        await message.reply(f"{get_emoji('no_entry')} Only bot admins can change spawn or bot settings.")
        return

    chat_id = message.chat.id
    settings = await get_or_create_group_settings(chat_id, db)

    settings.spawns_enabled = not settings.spawns_enabled
    await db.commit()

    if settings.spawns_enabled:
        status = f"{get_emoji('success')} <b>ENABLED</b>"
        detail = f"Characters will spawn every <b>{settings.spawn_threshold}</b> messages."
    else:
        status = f"{get_emoji('error')} <b>DISABLED</b>"
        detail = "No wild characters will spawn until re-enabled."

    text = (
        f"⚙️ Wild Spawn is now {status}\n"
        f"💬 {detail}\n\n"
        f"<i>Use /spawnsettings to view full settings.</i>"
    )
    await message.reply(text, parse_mode="HTML")

@router.message(Command("resetallspawns", "resetspawns", "resetgroupspawns"))
async def cmd_resetallspawns(message: Message, db: AsyncSession):
    """Admin command to reset spawn threshold to 700 messages across all external groups."""
    if not await is_bot_admin(message, db):
        await message.reply(f"{get_emoji('no_entry')} Only authorized bot admins can reset spawn settings.")
        return

    official_id = getattr(config, "OFFICIAL_CHAT_ID", -1003616974453)
    default_thresh = getattr(config, "DEFAULT_GROUP_SPAWN_THRESHOLD", 700)

    await set_db_global_spawn_threshold(db, default_thresh)

    stmt = (
        update(GroupSettings)
        .where(GroupSettings.chat_id != int(official_id))
        .values(spawn_threshold=int(default_thresh))
    )
    res = await db.execute(stmt)
    await db.commit()

    count = res.rowcount if hasattr(res, "rowcount") and res.rowcount is not None else "all"
    await message.reply(
        f"{get_emoji('success')} <b>SPAWN SETTINGS RESET COMPLETED!</b>\n\n"
        f"Reset spawn threshold to <b>{default_thresh} messages</b> across <code>{count}</code> external group(s)!\n"
        f"<i>Official community remains at {getattr(config, 'OFFICIAL_GROUP_SPAWN_THRESHOLD', 10)} messages.</i>",
        parse_mode="HTML"
    )

# ----------------------------------------------------
# ANSWER GUESS MONITOR & LEGACY SPAWNS (Catch-all for group chat)
# ----------------------------------------------------
@router.message(F.chat.type.in_({"group", "supergroup"}), ~F.text.startswith("/"))
async def group_message_monitor(message: Message, db: AsyncSession, bot):
    try:
        chat_id = message.chat.id
        
        # 1. Handle Active Nameguess game evaluation
        if chat_id in active_games and message.text:
            game = active_games[chat_id]
            guess = message.text.strip()

            from utils.formatters import get_clean_name
            # Normalize and split character name into words
            correct_clean = get_clean_name(game["character_name"]).lower()
            correct_words = [w.strip(".,()[]&") for w in correct_clean.split()]
            stop_words = {"and", "the", "of", "a", "d", "d.", "v2", "&"}
            correct_words_filtered = [w for w in correct_words if w and w not in stop_words]

            # Normalize and split guess into words
            guess_clean = get_clean_name(guess).lower()
            guess_words = [w.strip(".,()[]&") for w in guess_clean.split()]

            is_correct = False
            # Check if any word in the player's guess matches any of the character's major name words
            for gw in guess_words:
                if gw in correct_words_filtered:
                    is_correct = True
                    break
            
            # Fallback to exact comparison if filter removed all words
            if not is_correct and guess_clean == correct_clean:
                is_correct = True

            if is_correct:
                # Win! Clear active game timer & messages
                if game.get("timer_task"):
                    game["timer_task"].cancel()
                active_games.pop(chat_id)

                # Cleanup card & hints
                await cleanup_game_messages(chat_id, bot, game)

                user_id = message.from_user.id
                username = message.from_user.username or ""
                first_name = message.from_user.first_name or "Trainer"

                user = await get_or_create_user(db, user_id, username, first_name)
                from utils.winter import is_premium_user
                is_vip = is_premium_user(user)
                reward = game["reward"] * 2 if is_vip else game["reward"]
                user.coins += reward
                await db.commit()

                trainer_name = escape_html(first_name)
                ans_text = (
                    f"{get_emoji('party')} <b>Correct! {trainer_name} guessed it!</b>\n"
                    f"💡 Answer: <b>{escape_html(game['character_name'])}</b>\n"
                    f"{get_emoji('coin')} <b>+{reward}</b> coins added!{' (2× VIP)' if is_vip else ''}"
                )
                ans_msg = await message.reply(ans_text, parse_mode="HTML")
                schedule_message_deletion(bot, chat_id, ans_msg.message_id, 120)

                # Check if auto loop needs to continue
                if game.get("is_auto"):
                    await asyncio.sleep(2)
                    stmt = select(GroupSettings).where(GroupSettings.chat_id == chat_id)
                    res = await db.execute(stmt)
                    settings = res.scalar_one_or_none()
                    if settings and settings.auto_nameguess_enabled:
                        await start_nameguess_game(chat_id, db, bot, is_auto=True)
                return

        # 2. Increment message counter for wild character spawns
        settings = await get_or_create_group_settings(chat_id, db)

        if settings.spawns_enabled:
            settings.message_counter += 1
            if settings.message_counter >= settings.spawn_threshold:
                settings.message_counter = 0
                await db.commit()
                await spawn_character(chat_id, db, bot)
            else:
                await db.commit()
    except Exception as e:
        logger.error(f"Error in group_message_monitor: {e}")

    return
