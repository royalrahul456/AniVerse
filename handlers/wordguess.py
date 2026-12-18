import random
from typing import Dict, List, Tuple
from aiogram import Router, F
from aiogram.filters import BaseFilter, Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from utils.emojis import get_emoji, get_plain_emoji
from utils.formatters import format_blockquote, escape_html
from handlers.start import get_or_create_user
from utils.winter import is_premium_user

router = Router()

# Active games keyed by (chat_id, user_id) so multiple users in a group can play independently
active_wordguess_games: Dict[Tuple[int, int], dict] = {}

REWARDS_BY_LENGTH = {
    3: 150,
    4: 300,
    5: 500,
}

WORDS_BY_LENGTH: Dict[int, List[str]] = {
    3: [
        "ACE", "ACT", "ADD", "AGE", "AGO", "AID", "AIM", "AIR", "ALE", "ALL", "ANT", "ANY", "APE", "ARC", "ARE", "ARK",
        "ARM", "ART", "ASH", "ASK", "ATE", "AWE", "AXE", "BAD", "BAG", "BAN", "BAR", "BAT", "BAY", "BED", "BEE", "BEG",
        "BET", "BID", "BIG", "BIN", "BIT", "BOW", "BOX", "BOY", "BUD", "BUG", "BUN", "BUS", "BUT", "BUY", "CAB", "CAD",
        "CAM", "CAN", "CAP", "CAR", "CAT", "COB", "COD", "COG", "COP", "COT", "COW", "CRY", "CUB", "CUD", "CUE", "CUP",
        "CUR", "CUT", "DAB", "DAD", "DAM", "DAN", "DAY", "DEN", "DEW", "DID", "DIE", "DIG", "DIM", "DIN", "DIP", "DOC",
        "DOE", "DOG", "DOT", "DRY", "DUB", "DUD", "DUE", "DUG", "DUO", "DYE", "EAR", "EAT", "EBB", "EEL", "EGG", "EGO",
        "ELF", "ELK", "ELM", "END", "ERA", "EVE", "EYE", "FAB", "FAD", "FAN", "FAR", "FAT", "FAX", "FED", "FEE", "FEW",
        "FIB", "FIG", "FIN", "FIR", "FIT", "FIX", "FLU", "FLY", "FOB", "FOE", "FOG", "FOR", "FOX", "FRY", "FUN", "FUR",
        "GAB", "GAG", "GAP", "GAS", "GAY", "GEL", "GEM", "GET", "GIG", "GIN", "GNU", "GOB", "GOD", "GOT", "GUM", "GUN",
        "GUT", "GUY", "GYM", "HAD", "HAG", "HAM", "HAS", "HAT", "HAY", "HEM", "HEN", "HER", "HEW", "HEX", "HEY", "HID",
        "HIM", "HIP", "HIS", "HIT", "HOB", "HOG", "HOP", "HOT", "HOW", "HUB", "HUE", "HUG", "HUM", "HUT", "ICE", "ICY",
        "ILL", "IMP", "INK", "INN", "ION", "IRE", "IRK", "IVY", "JAB", "JAG", "JAM", "JAR", "JAW", "JAY", "JET", "JIG",
        "JOB", "JOG", "JOT", "JOY", "JUG", "JUT", "KEG", "KEN", "KEY", "KID", "KIN", "KIT", "LAB", "LAC", "LAD", "LAG",
        "LAP", "LAW", "LAX", "LAY", "LEA", "LED", "LEG", "LET", "LID", "LIE", "LIP", "LIT", "LOB", "LOG", "LOP", "LOT",
        "LOW", "LUG", "MAD", "MAG", "MAN", "MAP", "MAR", "MAT", "MAW", "MAX", "MAY", "MEN", "MET", "MID", "MIX", "MOB",
        "MOD", "MOM", "MOP", "MUD", "MUG", "MUM", "NAB", "NAG", "NAP", "NAY", "NET", "NEW", "NIB", "NIL", "NIP", "NIT",
        "NOD", "NOR", "NOT", "NOW", "NUN", "NUT", "OAF", "OAK", "OAR", "OAT", "ODD", "ODE", "OFF", "OFT", "OHM", "OIL",
        "OLD", "ONE", "OPT", "ORB", "ORE", "OUR", "OUT", "OVA", "OWE", "OWL", "OWN", "PAD", "PAL", "PAN", "PAP", "PAR",
        "PAT", "PAW", "PAY", "PEA", "PEG", "PEN", "PEP", "PER", "PET", "PEW", "PIE", "PIG", "PIN", "PIT", "PLY", "POD",
        "POP", "POT", "POW", "PRO", "PRY", "PUB", "PUG", "PUN", "PUP", "PUS", "PUT", "RAG", "RAM", "RAN", "RAP", "RAT",
        "RAW", "RAY", "RED", "REP", "RIB", "RID", "RIG", "RIM", "RIP", "ROB", "ROD", "ROE", "ROT", "ROW", "RUB", "RUG",
        "RUM", "RUN", "RUT", "RYE", "SAC", "SAD", "SAG", "SAP", "SAT", "SAW", "SAY", "SEA", "SET", "SEW", "SHE", "SHY",
        "SIN", "SIP", "SIR", "SIT", "SIX", "SKI", "SKY", "SLY", "SOB", "SOD", "SON", "SOP", "SOT", "SOW", "SOY", "SPA",
        "SPY", "STY", "SUB", "SUE", "SUM", "SUN", "SUP", "TAB", "TAD", "TAG", "TAN", "TAP", "TAR", "TAT", "TAX", "TEA",
        "TEN", "THE", "THY", "TIC", "TIE", "TIN", "TIP", "TOE", "TON", "TOO", "TOP", "TOT", "TOW", "TOY", "TRY", "TUB",
        "TUG", "TWO", "URN", "USE", "VAN", "VAT", "VET", "VEX", "VIA", "VIE", "VOW", "WAD", "WAG", "WAN", "WAR", "WAS",
        "WAX", "WAY", "WEB", "WED", "WEE", "WET", "WHO", "WHY", "WIG", "WIN", "WIT", "WOE", "WOK", "WON", "WOO", "WOW",
        "WRY", "YAK", "YAM", "YAP", "YAW", "YEA", "YES", "YET", "YIN", "YOU", "ZAP", "ZEN", "ZIG", "ZIP", "ZIT", "ZOO",
    ],
    4: [
        "ABLE", "ACHE", "ACID", "ACRE", "AGED", "AIDE", "ALLY", "ALSO", "AMID", "ARCH", "AREA", "ARMY", "ATOM", "AUNT",
        "AUTO", "AWAY", "AXIS", "BABY", "BACK", "BAIL", "BAKE", "BALL", "BAND", "BANE", "BANG", "BANK", "BARE", "BARK",
        "BARN", "BASE", "BASH", "BASS", "BATH", "BEAD", "BEAK", "BEAM", "BEAN", "BEAR", "BEAT", "BECK", "BEEF", "BEEN",
        "BEER", "BELL", "BELT", "BEND", "BENT", "BEST", "BETA", "BIAS", "BIKE", "BILE", "BILL", "BIND", "BIRD", "BITE",
        "BLOW", "BLUE", "BLUR", "BOAR", "BOAT", "BODY", "BOIL", "BOLD", "BOLT", "BOMB", "BOND", "BONE", "BOOK", "BOOM",
        "BOOT", "BORE", "BORN", "BOSS", "BOTH", "BOUT", "BOWL", "BRAG", "BRAN", "BRAT", "BRAY", "BRED", "BREW", "BRIM",
        "BROW", "BUCK", "BUFF", "BULB", "BULK", "BULL", "BUMP", "BURN", "BURP", "BURY", "BUSH", "BUST", "BUSY", "BYTE",
        "CAFE", "CAGE", "CAKE", "CALF", "CALL", "CALM", "CAME", "CAMP", "CANE", "CAPE", "CARD", "CARE", "CARP", "CART",
        "CASE", "CASH", "CAST", "CAVE", "CELL", "CENT", "CHAT", "CHEF", "CHEW", "CHIN", "CHIP", "CHOP", "CITE", "CITY",
        "CLAD", "CLAM", "CLAN", "CLAP", "CLAW", "CLAY", "CLIP", "CLOG", "CLOT", "CLUB", "CLUE", "COAL", "COAT", "COAX",
        "CODE", "COIL", "COIN", "COLD", "COLE", "COLT", "COMB", "COME", "CONE", "COOK", "COOL", "COPE", "COPY", "CORD",
        "CORE", "CORK", "CORN", "COST", "COSY", "COUP", "COVE", "COWL", "CRAB", "CRAG", "CRAM", "CREW", "CRIB", "CROP",
        "CROW", "CUBE", "CULT", "CURB", "CURE", "CURL", "CUTE", "CYAN", "DAME", "DAMP", "DARE", "DARK", "DARN", "DART",
        "DASH", "DATA", "DATE", "DAWN", "DAYS", "DAZE", "DEAD", "DEAF", "DEAL", "DEAN", "DEAR", "DEBT", "DECK", "DEED",
        "DEEM", "DEEP", "DEER", "DEMO", "DENY", "DESK", "DIAL", "DICE", "DIED", "DIET", "DIME", "DINE", "DING", "DIRE",
        "DIRT", "DISC", "DISH", "DISK", "DIVE", "DOCK", "DOES", "DOLE", "DOLL", "DOME", "DONE", "DOOM", "DOOR", "DOPE",
        "DOSE", "DOTE", "DOVE", "DOWN", "DRAB", "DRAG", "DRAM", "DRAW", "DREW", "DRIP", "DROP", "DRUG", "DRUM", "DUAL",
        "DUCK", "DUCT", "DUDE", "DUEL", "DUET", "DUKE", "DULL", "DULY", "DUMB", "DUMP", "DUNE", "DUNG", "DUSK", "DUST",
        "DUTY", "DYED", "EACH", "EARL", "EARN", "EARS", "EASE", "EAST", "EASY", "ECHO", "EDGE", "EDIT", "EELS", "ELSE",
        "EMIT", "ENDS", "ENVY", "EPIC", "EVEN", "EVER", "EVIL", "EXAM", "EXIT", "EYED", "FACE", "FACT", "FADE", "FAIL",
        "FAIR", "FAKE", "FALL", "FAME", "FANG", "FARE", "FARM", "FAST", "FATE", "FAWN", "FEAR", "FEAT", "FEED", "FEEL",
        "FEET", "FELL", "FELT", "FEND", "FERN", "FEST", "FEUD", "FILE", "FILL", "FILM", "FIND", "FINE", "FIRE", "FIRM",
        "FISH", "FIST", "FIVE", "FLAG", "FLAP", "FLAT", "FLAW", "FLEA", "FLED", "FLEE", "FLEW", "FLEX", "FLIP", "FLIT",
        "FLOG", "FLOW", "FLUX", "FOAM", "FOIL", "FOLD", "FOLK", "FOND", "FONT", "FOOD", "FOOL", "FOOT", "FORD", "FORE",
        "FORK", "FORM", "FORT", "FOUL", "FOUR", "FOWL", "FRAY", "FREE", "FRET", "FROG", "FROM", "FUEL", "FULL", "FUME",
        "FUND", "FUNK", "FURY", "FUSE", "FUSS", "GAIN", "GAIT", "GALA", "GALE", "GALL", "GAME", "GANG", "GAPE", "GARB",
        "GASH", "GASP", "GATE", "GAVE", "GAZE", "GEAR", "GEEK", "GEMS", "GENE", "GENT", "GERM", "GIFT", "GILD", "GILL",
        "GIRL", "GIST", "GIVE", "GLAD", "GLEE", "GLEN", "GLOW", "GLUE", "GLUT", "GNAT", "GNAW", "GOAD", "GOAL", "GOAT",
        "GOLD", "GOLF", "GONE", "GOOD", "GORE", "GORY", "GOWN", "GRAB", "GRAD", "GRAM", "GRAY", "GREW", "GREY", "GRID",
        "GRIM", "GRIN", "GRIP", "GRIT", "GROW", "GRUB", "GULF", "GULL", "GULP", "GURU", "GUSH", "GUST", "HACK", "HAIL",
        "HAIR", "HALE", "HALF", "HALL", "HALO", "HALT", "HAND", "HANG", "HANK", "HARD", "HARE", "HARK", "HARM", "HARP",
        "HASH", "HAST", "HATE", "HATH", "HAUL", "HAVE", "HAWK", "HAZE", "HAZY", "HEAD", "HEAL", "HEAP", "HEAR", "HEAT",
        "HEED", "HEEL", "HEFT", "HEIR", "HELD", "HELL", "HELM", "HELP", "HEMP", "HERB", "HERD", "HERE", "HERO", "HERS",
        "HIDE", "HIGH", "HIKE", "HILL", "HILT", "HIND", "HINT", "HIRE", "HISS", "HIVE", "HOAX", "HOCK", "HOLD", "HOLE",
        "HOLY", "HOME", "HONE", "HOOD", "HOOF", "HOOK", "HOOP", "HOOT", "HOPE", "HORN", "HOSE", "HOST", "HOUR", "HOWL",
        "HUFF", "HUGE", "HULK", "HULL", "HUMP", "HUNG", "HUNK", "HUNT", "HURL", "HURT", "HUSH", "HUSK", "HYMN", "HYPE",
        "ICED", "ICON", "IDEA", "IDLE", "IDLY", "IDOL", "INCH", "INFO", "INTO", "IRON", "ISLE", "ITEM", "JADE", "JAIL",
        "JAZZ", "JEAN", "JEEP", "JEER", "JERK", "JEST", "JILT", "JINX", "JOIN", "JOKE", "JOLT", "JOSH", "JOTS", "JUDO",
        "JUMP", "JUNE", "JUNK", "JURY", "JUST", "JUTE", "KEEN", "KEEP", "KELP", "KEPT", "KICK", "KIDS", "KILL", "KILN",
        "KILT", "KIND", "KING", "KISS", "KITE", "KNEE", "KNEW", "KNIT", "KNOB", "KNOT", "KNOW", "LACE", "LACK", "LACY",
        "LADE", "LADY", "LAID", "LAIR", "LAKE", "LAMB", "LAME", "LAMP", "LAND", "LANE", "LANK", "LARD", "LARK", "LASH",
        "LASS", "LAST", "LATE", "LAUD", "LAVA", "LAWN", "LAWS", "LAYS", "LAZE", "LAZY", "LEAD", "LEAF", "LEAK", "LEAN",
        "LEAP", "LEER", "LEFT", "LEND", "LENS", "LENT", "LESS", "LEST", "LEVY", "LEWD", "LIAR", "LICK", "LIDS", "LIED",
        "LIEN", "LIES", "LIFE", "LIFT", "LIKE", "LILT", "LILY", "LIMB", "LIME", "LIMP", "LINE", "LINK", "LINT", "LION",
        "LIPS", "LIST", "LIVE", "LOAD", "LOAF", "LOAM", "LOAN", "LOBE", "LOCK", "LODE", "LOFT", "LOGO", "LOIN", "LONE",
        "LONG", "LOOK", "LOOM", "LOOP", "LOOT", "LORD", "LORE", "LOSE", "LOSS", "LOST", "LOTS", "LOUD", "LOUT", "LOVE",
        "LUAU", "LUCK", "LUGE", "LULL", "LUMP", "LUNG", "LURE", "LURK", "LUSH", "LUST", "LUTE", "LUXE", "LYNX", "LYRE",
    ],
    5: [
        "ABOUT", "ABOVE", "ACTOR", "ACUTE", "ADMIT", "ADOPT", "ADULT", "AFTER", "AGAIN", "AGENT", "AGREE", "AHEAD",
        "ALARM", "ALBUM", "ALERT", "ALIEN", "ALIGN", "ALIKE", "ALIVE", "ALLOW", "ALONE", "ALONG", "ALTER", "AMONG",
        "ANGEL", "ANGER", "ANGLE", "ANGRY", "ANIME", "APART", "APPLE", "APPLY", "ARENA", "ARGUE", "ARISE", "ARMOR",
        "ARRAY", "ARROW", "ASIDE", "ASSET", "AUDIO", "AUDIT", "AVOID", "AWARD", "AWARE", "BADGE", "BADLY", "BAKER",
        "BASES", "BASIC", "BASIS", "BEACH", "BEGAN", "BEGIN", "BEING", "BELOW", "BENCH", "BIRTH", "BLACK", "BLADE",
        "BLAME", "BLANK", "BLAST", "BLAZE", "BLEED", "BLEND", "BLESS", "BLIND", "BLOCK", "BLOOD", "BLOOM", "BOARD",
        "BOOST", "BOOTH", "BOUND", "BRAIN", "BRAND", "BRAVE", "BREAD", "BREAK", "BREED", "BRICK", "BRIDE", "BRIEF",
        "BRING", "BROAD", "BROKE", "BROWN", "BUILD", "BUILT", "BUYER", "CABLE", "CALIF", "CARRY", "CATCH", "CAUSE",
        "CHAIN", "CHAIR", "CHAOS", "CHARM", "CHART", "CHASE", "CHEAP", "CHECK", "CHEST", "CHIEF", "CHILD", "CHINA",
        "CHOSE", "CIVIL", "CLAIM", "CLASS", "CLEAN", "CLEAR", "CLICK", "CLOCK", "CLOSE", "CLOUD", "COACH", "COAST",
        "COLOR", "COULD", "COUNT", "COURT", "COVER", "CRAFT", "CRASH", "CRAZY", "CREAM", "CRIME", "CROSS", "CROWD",
        "CROWN", "CURVE", "CYCLE", "DAILY", "DANCE", "DATED", "DEALT", "DEATH", "DEBUT", "DELAY", "DELTA", "DENSE",
        "DEPTH", "DOING", "DOUBT", "DOZEN", "DRAFT", "DRAMA", "DRAWN", "DREAM", "DRESS", "DRILL", "DRINK", "DRIVE",
        "DROVE", "DYING", "EAGER", "EARLY", "EARTH", "EIGHT", "ELITE", "EMPTY", "ENEMY", "ENJOY", "ENTER", "ENTRY",
        "EQUAL", "ERROR", "EVENT", "EVERY", "EXACT", "EXIST", "EXTRA", "FAITH", "FALSE", "FAULT", "FIBER", "FIELD",
        "FIFTH", "FIFTY", "FIGHT", "FINAL", "FIRST", "FIXED", "FLAME", "FLASH", "FLEET", "FLOOR", "FLUID", "FOCUS",
        "FORCE", "FORTH", "FORTY", "FORUM", "FOUND", "FRAME", "FRANK", "FRAUD", "FRESH", "FRONT", "FRUIT", "FULLY",
        "FUNNY", "GHOST", "GIANT", "GIVEN", "GLASS", "GLOBE", "GLORY", "GOING", "GRACE", "GRADE", "GRAND", "GRANT",
        "GRASS", "GRAVE", "GREAT", "GREEN", "GROSS", "GROUP", "GROWN", "GUARD", "GUESS", "GUEST", "GUIDE", "HAPPY",
        "HARRY", "HEART", "HEAVY", "HENCE", "HENRY", "HORSE", "HOTEL", "HOUSE", "HUMAN", "IDEAL", "IMAGE", "INDEX",
        "INNER", "INPUT", "ISSUE", "JAPAN", "JIMMY", "JOINT", "JONES", "JUDGE", "KNOWN", "LABEL", "LARGE", "LASER",
        "LATER", "LAUGH", "LAYER", "LEARN", "LEASE", "LEAST", "LEAVE", "LEGAL", "LEVEL", "LEWIS", "LIGHT", "LIMIT",
        "LINKS", "LIVES", "LOCAL", "LOGIC", "LOOSE", "LOWER", "LUCKY", "LUNCH", "LYING", "MAGIC", "MAJOR", "MAKER",
        "MANGA", "MARCH", "MARIA", "MATCH", "MAYBE", "MAYOR", "MEANT", "MEDIA", "METAL", "MIGHT", "MINOR", "MINUS",
        "MIXED", "MODEL", "MONEY", "MONTH", "MORAL", "MOTOR", "MOUNT", "MOUSE", "MOUTH", "MOVIE", "MUSIC", "NEEDS",
        "NEVER", "NEWLY", "NIGHT", "NOISE", "NORTH", "NOTED", "NOVEL", "NURSE", "OCCUR", "OCEAN", "OFFER", "OFTEN",
        "ORDER", "OTHER", "OUGHT", "PAINT", "PANEL", "PAPER", "PARTY", "PEACE", "PETER", "PHASE", "PHONE", "PHOTO",
        "PIECE", "PILOT", "PITCH", "PLACE", "PLAIN", "PLANE", "PLANT", "PLATE", "POINT", "POUND", "POWER", "PRESS",
        "PRICE", "PRIDE", "PRIME", "PRINT", "PRIOR", "PRIZE", "PROOF", "PROUD", "PROVE", "QUEEN", "QUICK", "QUIET",
        "QUITE", "RADIO", "RAISE", "RANGE", "RAPID", "RATIO", "REACH", "REACT", "READY", "REFER", "RIGHT", "RIVAL",
        "RIVER", "ROBIN", "ROGER", "ROMAN", "ROUGH", "ROUND", "ROUTE", "ROYAL", "RURAL", "SCALE", "SCENE", "SCOPE",
        "SCORE", "SENSE", "SERVE", "SEVEN", "SHALL", "SHAPE", "SHARE", "SHARP", "SHEET", "SHELF", "SHELL", "SHIFT",
        "SHINE", "SHIRT", "SHOCK", "SHOOT", "SHORT", "SHOWN", "SIGHT", "SINCE", "SIXTH", "SIXTY", "SIZED", "SKILL",
        "SLEEP", "SLIDE", "SMALL", "SMART", "SMILE", "SMITH", "SMOKE", "SOLID", "SOLVE", "SORRY", "SOUND", "SOUTH",
        "SPACE", "SPARE", "SPEAK", "SPEED", "SPEND", "SPENT", "SPLIT", "SPOKE", "SPORT", "STAFF", "STAGE", "STAKE",
        "STAND", "START", "STATE", "STEAM", "STEEL", "STICK", "STILL", "STOCK", "STONE", "STOOD", "STORE", "STORM",
        "STORY", "STRIP", "STUCK", "STUDY", "STUFF", "STYLE", "SUGAR", "SUITE", "SUPER", "SWEET", "TABLE", "TAKEN",
        "TASTE", "TAXES", "TEACH", "TEETH", "TERRY", "TEXAS", "THANK", "THEFT", "THEIR", "THEME", "THERE", "THESE",
        "THICK", "THING", "THINK", "THIRD", "THOSE", "THREE", "THREW", "THROW", "TIGHT", "TIMES", "TIRED", "TITLE",
        "TODAY", "TOPIC", "TOTAL", "TOUCH", "TOUGH", "TOWER", "TRACK", "TRADE", "TRAIN", "TREAT", "TREND", "TRIAL",
        "TRIED", "TRIES", "TRUCK", "TRULY", "TRUST", "TRUTH", "TWICE", "UNDER", "UNDUE", "UNION", "UNITY", "UNTIL",
        "UPPER", "UPSET", "URBAN", "USAGE", "USUAL", "VALID", "VALUE", "VIDEO", "VIRUS", "VISIT", "VITAL", "VOICE",
        "WASTE", "WATCH", "WATER", "WHEEL", "WHERE", "WHICH", "WHILE", "WHITE", "WHOLE", "WHOSE", "WOMAN", "WOMEN",
        "WORLD", "WORRY", "WORSE", "WORST", "WORTH", "WOULD", "WOUND", "WRITE", "WRONG", "WROTE", "YIELD", "YOUNG",
        "YOUTH",
    ],
}


def evaluate_wordguess(guess: str, target: str) -> str:
    """Evaluates guess against target using standard Wordle duplicate-safe coloring."""
    n = len(target)
    result = ["⬛"] * n
    remaining: Dict[str, int] = {}

    for i in range(n):
        if guess[i] == target[i]:
            result[i] = "🟩"
        else:
            remaining[target[i]] = remaining.get(target[i], 0) + 1

    for i in range(n):
        if result[i] == "🟩":
            continue
        ch = guess[i]
        if remaining.get(ch, 0) > 0:
            result[i] = "🟨"
            remaining[ch] -= 1

    return "".join(result)


def format_wordguess_board(game: dict) -> str:
    length = game["length"]
    guesses = game["guesses"]
    attempts = len(guesses)

    # Show last 10 guesses so board never overflows Telegram limits on unlimited attempts
    visible = guesses[-10:]
    rows = []
    if len(guesses) > 10:
        rows.append(f"<i>...showing last 10 of {attempts} attempts...</i>")
    for g, tiles in visible:
        spaced = " ".join(list(g))
        rows.append(f"{tiles}  <code>{spaced}</code>")

    board_text = "\n".join(rows) if rows else f"<i>Type any {length}-letter word in chat to guess!</i>"
    dead_letters = " ".join(sorted(game["dead"])) if game["dead"] else "None"

    return (
        f"🧩 <b>WORDGUESS ({length} LETTERS)</b>\n\n"
        + format_blockquote(
            f"{board_text}\n\n"
            f"🔢 <b>Attempts:</b> {attempts} (Unlimited)\n"
            f"⬛ <b>Eliminated:</b> <code>{dead_letters}</code>\n"
            f"🪙 <b>Reward:</b> {game['reward']:,} Gold (2× for VIP)"
        )
    )


def get_mode_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="3️⃣ 3 Letters (150 🪙)", callback_data="wg_start:3"),
        InlineKeyboardButton(text="4️⃣ 4 Letters (300 🪙)", callback_data="wg_start:4"),
    )
    builder.row(
        InlineKeyboardButton(text="5️⃣ 5 Letters (500 🪙)", callback_data="wg_start:5"),
    )
    builder.row(
        InlineKeyboardButton(text="🎮 Back to Games", callback_data="dm_games"),
    )
    return builder.as_markup()


def get_active_game_keyboard(length: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔄 New Word", callback_data=f"wg_start:{length}"),
            InlineKeyboardButton(text="🏳️ Give Up", callback_data="wg_stop"),
        ]
    ])


def get_finished_keyboard(length: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"🔄 Play {length}-Letter Again", callback_data=f"wg_start:{length}"),
            InlineKeyboardButton(text="🎯 Switch Mode", callback_data="game_wordguess"),
        ]
    ])


async def start_wordguess_round(event, length: int):
    chat_id = event.chat.id if isinstance(event, Message) else event.message.chat.id
    user_id = event.from_user.id
    word = random.choice(WORDS_BY_LENGTH[length])
    game = {
        "length": length,
        "target": word,
        "guesses": [],
        "dead": set(),
        "reward": REWARDS_BY_LENGTH[length],
    }
    active_wordguess_games[(chat_id, user_id)] = game
    text = format_wordguess_board(game)
    kb = get_active_game_keyboard(length)

    if isinstance(event, CallbackQuery):
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        await event.answer(f"Started {length}-letter WordGuess!")
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data == "game_wordguess")
@router.message(Command("wordguess", "wg"))
async def cmd_wordguess(event):
    if isinstance(event, Message):
        parts = (event.text or "").strip().split()
        if len(parts) > 1 and parts[1].isdigit():
            length = int(parts[1])
            if length in (3, 4, 5):
                await start_wordguess_round(event, length)
                return

    text = (
        "🧩 <b>WORDGUESS ARENA</b>\n\n"
        + format_blockquote(
            "Guess the secret English word! Unlimited games &amp; unlimited attempts.\n\n"
            "🟩 = Right letter, right spot\n"
            "🟨 = Right letter, wrong spot\n"
            "⬛ = Letter not in word\n\n"
            "Choose a word length below (or use <code>/wg 3</code>, <code>/wg 4</code>, <code>/wg 5</code>):"
        )
    )
    kb = get_mode_keyboard()
    if isinstance(event, CallbackQuery):
        await event.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        await event.answer()
    else:
        await event.reply(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("wg_start:"))
async def cb_wordguess_start(callback: CallbackQuery):
    try:
        length = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        length = 5
    if length not in (3, 4, 5):
        length = 5
    await start_wordguess_round(callback, length)


@router.callback_query(F.data == "wg_stop")
async def cb_wordguess_stop(callback: CallbackQuery):
    key = (callback.message.chat.id, callback.from_user.id)
    game = active_wordguess_games.pop(key, None)
    if not game:
        await callback.answer(f"{get_plain_emoji('error')} No active WordGuess game found.", show_alert=True)
        return

    text = (
        f"🏳️ <b>WORDGUESS ENDED</b>\n\n"
        + format_blockquote(
            f"The secret word was: <b>{game['target']}</b>\n"
            f"Attempts made: <b>{len(game['guesses'])}</b>"
        )
    )
    await callback.message.edit_text(text, parse_mode="HTML", reply_markup=get_finished_keyboard(game["length"]))
    await callback.answer("Game ended!")


class ActiveWordGuessFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if not message.text or not message.from_user:
            return False
        text = message.text.strip()
        if text.startswith("/") or not text.isalpha():
            return False
        key = (message.chat.id, message.from_user.id)
        game = active_wordguess_games.get(key)
        if not game:
            return False
        return len(text) == game["length"]


@router.message(ActiveWordGuessFilter())
async def handle_wordguess_input(message: Message, db: AsyncSession):
    key = (message.chat.id, message.from_user.id)
    game = active_wordguess_games.get(key)
    if not game:
        return

    guess = message.text.strip().upper()
    target = game["target"]
    tiles = evaluate_wordguess(guess, target)
    game["guesses"].append((guess, tiles))

    for ch in guess:
        if ch not in target:
            game["dead"].add(ch)

    if guess == target:
        active_wordguess_games.pop(key, None)
        user = await get_or_create_user(
            db,
            message.from_user.id,
            message.from_user.username or "",
            message.from_user.first_name or "Trainer",
        )
        is_vip = is_premium_user(user)
        reward = game["reward"] * 2 if is_vip else game["reward"]
        user.coins += reward
        user.wordguess_wins = (user.wordguess_wins or 0) + 1
        await db.commit()
        from handlers.achievements import check_and_award_achievements
        newly = await check_and_award_achievements(db, user)
        ach_line = "".join(f"\n🏅 <b>Unlocked:</b> {t} (+{r:,} 🪙)" for t, r in newly)

        attempts = len(game["guesses"])
        win_text = (
            f"{get_emoji('party')} <b>WORD SOLVED!</b>\n\n"
            + format_blockquote(
                f"{tiles}  <code>{' '.join(list(guess))}</code>\n\n"
                f"🏆 <b>Word:</b> <b>{target}</b>\n"
                f"🔢 <b>Attempts:</b> {attempts}\n"
                f"{get_emoji('coin')} <b>+{reward:,} Gold</b> earned!{' (2× VIP)' if is_vip else ''}\n"
                f"💳 <b>Balance:</b> {user.coins:,} Gold{ach_line}"
            )
        )
        await message.reply(win_text, parse_mode="HTML", reply_markup=get_finished_keyboard(game["length"]))
        return

    board = format_wordguess_board(game)
    await message.reply(board, parse_mode="HTML", reply_markup=get_active_game_keyboard(game["length"]))
