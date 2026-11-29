import json
import os

SETTINGS_FILE = "data/settings.json"
DEFAULT_ANIME_BANNER = "https://images7.alphacoders.com/133/1331826.jpeg"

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
    settings = _load_settings()
    default_val = settings.get("cover_media", DEFAULT_ANIME_BANNER)
    return settings.get(f"{category}_cover", default_val)

def set_cover_media(category: str, media_url_or_id: str):
    settings = _load_settings()
    settings[f"{category}_cover"] = media_url_or_id
    if category == "start":
        settings["cover_media"] = media_url_or_id
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    with open(SETTINGS_FILE, "w") as f:
        json.dump(settings, f, indent=2)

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
