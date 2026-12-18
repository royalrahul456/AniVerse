from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from sqlalchemy import text
import config

engine = create_async_engine(
    config.DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
)

AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
Base = declarative_base()

async def init_db():
    # Import all models so Base.metadata is fully populated before create_all
    import database.models
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with engine.begin() as conn:
        try:
            await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS bot_emojis (
                key VARCHAR(50) PRIMARY KEY,
                emoji VARCHAR(255) NOT NULL,
                updated_at TIMESTAMP
            )
            """))
        except Exception as e:
            print(f"Error creating bot_emojis table: {e}")

    async with engine.begin() as conn:
        try:
            await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key VARCHAR(50) PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TIMESTAMP
            )
            """))
        except Exception as e:
            print(f"Error creating bot_settings table: {e}")

    # Fix any legacy underscore emoji_id tags to emoji-id in bot_emojis and rarity_types
    async with engine.begin() as conn:
        try:
            await conn.execute(text("UPDATE bot_emojis SET emoji = REPLACE(emoji, 'emoji_id=', 'emoji-id=') WHERE emoji LIKE '%emoji_id=%'"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("UPDATE rarity_types SET emoji = REPLACE(emoji, 'emoji_id=', 'emoji-id=') WHERE emoji LIKE '%emoji_id=%'"))
        except Exception:
            pass

    # Safe dynamic column migrations
    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN last_weekly TIMESTAMP"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN last_monthly TIMESTAMP"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN last_yearly TIMESTAMP"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE active_spawns ADD COLUMN message_id INTEGER"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE rarity_types ADD COLUMN claim_enabled BOOLEAN DEFAULT FALSE"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE rarity_types ADD COLUMN claim_weight INTEGER DEFAULT 10"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE group_settings ADD COLUMN auto_nameguess_enabled BOOLEAN DEFAULT FALSE"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN rob_shields INTEGER DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN wordguess_wins INTEGER DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN robs_blocked INTEGER DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN has_started_dm BOOLEAN DEFAULT FALSE"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_characters_user_id ON user_characters (user_id)"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE user_daily_limits ADD COLUMN rob_count INTEGER DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE user_daily_limits ADD COLUMN last_rob_at BIGINT DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN snowflakes INTEGER DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE users ADD COLUMN winter_catches INTEGER DEFAULT 0"))
        except Exception:
            pass

    for sql in [
        "ALTER TABLE winter_event_progress ADD COLUMN daily_quest_date VARCHAR(20)",
        "ALTER TABLE winter_event_progress ADD COLUMN daily_catches INTEGER DEFAULT 0",
        "ALTER TABLE winter_event_progress ADD COLUMN daily_boss_hits INTEGER DEFAULT 0",
        "ALTER TABLE winter_event_progress ADD COLUMN daily_quest_claimed BOOLEAN DEFAULT FALSE",
        "ALTER TABLE winter_event_progress ADD COLUMN last_vip_winter_date VARCHAR(20)",
        "ALTER TABLE winter_event_progress ADD COLUMN last_winter_claim_at BIGINT DEFAULT 0",
        "ALTER TABLE winter_bosses ADD COLUMN level INTEGER DEFAULT 1",
    ]:
        async with engine.begin() as conn:
            try:
                await conn.execute(text(sql))
            except Exception:
                pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("ALTER TABLE user_daily_limits ADD COLUMN last_vip_claim_at BIGINT DEFAULT 0"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_characters_character_id ON user_characters (character_id)"))
        except Exception:
            pass

    # Reset legacy spawn settings (e.g. 5 set by previous group admins) to default 700 msgs
    async with engine.begin() as conn:
        try:
            official_id = getattr(config, "OFFICIAL_CHAT_ID", -1003616974453)
            default_thresh = getattr(config, "DEFAULT_GROUP_SPAWN_THRESHOLD", 700)
            await conn.execute(text(f"UPDATE group_settings SET spawn_threshold = {int(default_thresh)} WHERE chat_id != {int(official_id)} AND spawn_threshold <= 5"))
        except Exception:
            pass

    async with engine.begin() as conn:
        try:
            if "sqlite" in str(engine.url):
                await conn.execute(text("PRAGMA journal_mode=WAL;"))
                await conn.execute(text("PRAGMA synchronous=NORMAL;"))
        except Exception:
            pass

async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
