import json
import os

SETTINGS_FILE = "data/settings.json"
DEFAULT_ANIME_BANNER = "https://images7.alphacoders.com/133/1331826.jpeg"
_COVER_CACHE: dict[str, str] = {}

def _load_settings() -> dict:
    if not os.path.exists(SETTINGS_FILE):
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w") as f:
            json.dump({"cover_media": DEFAULT_ANIME_BANNER}, f)
        return {"cover_media": DEFAULT_ANIME_BANNER}
    try:
        with open(SETTINGS_FILE, "r") as f:
            data = json.load(f)
            if "pokeapi" in data.get("cover_media", "").lower():
                data["cover_media"] = DEFAULT_ANIME_BANNER
            return data
    except Exception:
        return {"cover_media": DEFAULT_ANIME_BANNER}

def get_cover_media(category: str = "start") -> str:
    if f"{category}_cover" in _COVER_CACHE:
        return _COVER_CACHE[f"{category}_cover"]
    settings = _load_settings()
    default_val = _COVER_CACHE.get("cover_media") or settings.get("cover_media", DEFAULT_ANIME_BANNER)
    return settings.get(f"{category}_cover", default_val)

def set_cover_media(category: str, media_url_or_id: str):
    _COVER_CACHE[f"{category}_cover"] = media_url_or_id
    if category == "start":
        _COVER_CACHE["cover_media"] = media_url_or_id
    settings = _load_settings()
    settings[f"{category}_cover"] = media_url_or_id
    if category == "start":
        settings["cover_media"] = media_url_or_id
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f, indent=2)

async def load_cover_media_from_db(db):
    """Loads persisted cover media URLs/file_ids from bot_settings into cache and settings.json."""
    try:
        from database.models import BotSetting
        from sqlalchemy import select
        res = await db.execute(select(BotSetting).where(BotSetting.key.like("cover_%")))
        rows = res.scalars().all()
        if not rows:
            return
        settings = _load_settings()
        for row in rows:
            if not row.value:
                continue
            if row.key == "cover_media":
                _COVER_CACHE["cover_media"] = row.value
                settings["cover_media"] = row.value
            elif row.key.startswith("cover_"):
                cat = row.key[len("cover_"):]
                _COVER_CACHE[f"{cat}_cover"] = row.value
                settings[f"{cat}_cover"] = row.value
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        with open(SETTINGS_FILE, "w") as f:
            json.dump(settings, f, indent=2)
    except Exception:
        pass

async def save_cover_media_db(db, category: str, media_url_or_id: str):
    """Persists cover media in both local settings.json/cache and the bot_settings database table."""
    set_cover_media(category, media_url_or_id)
    try:
        import datetime
        from database.models import BotSetting
        from sqlalchemy import select
        keys_to_save = [(f"cover_{category}", media_url_or_id)]
        if category == "start":
            keys_to_save.append(("cover_media", media_url_or_id))
        for k, val in keys_to_save:
            res = await db.execute(select(BotSetting).where(BotSetting.key == k))
            existing = res.scalar_one_or_none()
            if existing:
                existing.value = val
                existing.updated_at = datetime.datetime.utcnow()
            else:
                db.add(BotSetting(key=k, value=val))
        await db.commit()
    except Exception:
        pass

def get_global_spawn_threshold() -> int:
    import config
    settings = _load_settings()
    default_val = getattr(config, "DEFAULT_GROUP_SPAWN_THRESHOLD", 700)
    try:
        return int(settings.get("group_spawn_threshold", default_val))
    except (ValueError, TypeError):
        return default_val

def set_global_spawn_threshold(val: int):
    settings = _load_settings()
    settings["group_spawn_threshold"] = int(val)
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f, indent=2)


def get_winter_event_enabled() -> bool:
    import config
    settings = _load_settings()
    default_val = getattr(config, "WINTER_EVENT_ACTIVE", True)
    val = settings.get("winter_event_enabled", default_val)
    if isinstance(val, bool):
        return val
    return str(val).lower() in ("true", "1", "yes", "on")


def set_winter_event_enabled(enabled: bool):
    import config
    settings = _load_settings()
    settings["winter_event_enabled"] = bool(enabled)
    config.WINTER_EVENT_ACTIVE = bool(enabled)
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f, indent=2)
