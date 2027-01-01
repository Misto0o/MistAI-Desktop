# ============================================================
# CONFIG MODULE
# ============================================================
#
# Shared constants, settings read at call time, paths and small text
# utilities, plus the backend URL/key choice and API error wording.
#
# SECTION INDEX
#   1. VERSION, URLS AND MODELS
#   2. PROVIDER HEALTH (failure categories, key breaker, all-failed)
#   3. ROUTER TIMEOUT
#   4. LISTENING LOOP AND PUSH-TO-TALK TIMING
#   5. TALK SHORTCUT
#   6. TITLE DASHES
#   7. WINDOW TITLE NORMALIZATION
#   8. YES AND NO PATTERNS
#   9. CONFIRMATION ANSWERS
#   10. VOICE, APPS AND ENTER RULES
#   11. ENVIRONMENT FLAGS
#   12. VERBOSE BANNER STATE
#   13. VERBOSE LOGS FLAG
#   14. VERBOSE BANNER AND READ TRACING
#   15. CONTENT-FREE LOG TEXT
#   16. LOGGED PARAMETERS AND KEYS
#   17. LOGGABLE KEY NAMES
#   18. STEP PARAMETER LOGGING
#   19. RESTORE AND VISION GATING FLAGS
#   20. LAZY VISION MODE
#   21. BATCHING, SINGLE-SHOT AND READ FLAGS
#   22. ORB SIZES
#   23. ORB BACKGROUND
#   24. ORB DEBUG AND MOTION FLAGS
#   25. ORB MOTION STYLE
#   26. ENV-OR-SAVED SWITCHES
#   27. FLOATING ORB SWITCH -> FLIGHT, POINTER, IDLE DRIFT
#   28. PANEL ANCHOR OVERRIDE (DEVELOPER ONLY)
#   29. VISION CLICK NUDGE
#   30. CONFIRMATION LISTEN SETTINGS
#   31. CONFIRMATION LISTEN PROFILE
#   32. RE-MINIMIZE AFTER CONFIRMATION
#   33. RECIPIENT MATCH LIMITS
#   34. PERSON NAME NORMALIZATION
#   35. RECIPIENT MATCH
#   36. ASK BEFORE SENDING
#   37. MESSAGES SWITCH MAPPING
#   38. GROUNDED SEND CHECK
#   39. VOICE DIAGNOSTICS FLAG
#   40. NARRATION MODES
#   41. NARRATION MODE
#   42. WAKE CLIPS, HOTKEYS AND FACT CATEGORIES
#   43. FACTS FILE PATH
#   44. DATABASE PATH
#   45. HISTORY RETENTION DEFAULT
#   46. HISTORY RETENTION
#   47. OWN PROCESS AND APP ALIASES
#   48. APP NOTES
#   49. PROCESS NAME NORMALIZATION
#   50. APP PROCESS NAMES
#   51. VENDOR PREFIXES
#   52. PROCESS NAME CORES
#   53. PROCESS MATCHING
#   54. TRACKED PROCESSES AND SECRET FILE PATTERNS
#   55. SECRET FILE REFERENCES
#   56. OUTBOUND SCRUB PATTERNS
#   57. CARD NUMBER CHECKSUM
#   58. OUTBOUND SCRUB
#   59. INJECTION FLAGS
#   59b. UNTRUSTED CONTEXT FLAG
#   60. SECRET OUTPUT GUARD
#   61. CREDENTIAL FAILURE PATTERNS
#   62. CREDENTIAL FAILURE HINT
#   63. SEARCH ENGINES AND ROUTES
#   64. BLOCKED SEARCH PAGES
#   65. PAGE PROBLEMS: LOADED BUT EMPTY OR BLOCKED
#   66. SECRET TEXT GUARD
#   67. BUNDLED RESOURCE PATHS
#   68. JAVASCRIPT STRING ESCAPING
#   69. TESSERACT SETUP
#   70. BACKEND SELECTION
#   71. API ERROR REDACTION
#   71b. SHARED BACKEND CONNECTION
#   72. API ERROR WORDING
#   73. BACKEND URL AND KEY
#   74. CRASH LOG
#   75. COMTYPES CACHE
#   76. DESTRUCTIVE GUARD AND AUDIT TRAIL
#   77. NEVER-READ APPS
#   78. NEVER-READ WEBSITES
# ============================================================

"""
core/config.py — shared constants, paths, and small text utilities.
"""

import sys
import os
import re
import difflib
import threading
import unicodedata
import urllib.parse
import json
import time
from http.cookiejar import DefaultCookiePolicy

import requests


# ============================================================
# VERSION, URLS AND MODELS
# ============================================================

VERSION = "2.0"
STATUS_URL = "https://mist-ai.fly.dev/api/status"
# The backend's web search route (planner BACKEND WEB SEARCH RESULTS).
TAVILY_URL = "https://mist-ai.fly.dev/tavily"
MODEL = "gemini"

# The developer's own copy skips the backend's free limits. The secret comes
# from .env only (never hardcode it) and is sent to our backend and nowhere else.
OWNER_SECRET_ENV = "MISTAI_OWNER_SECRET"


def with_owner(headers, url):
    """`headers`, plus the owner secret when it is set and `url` is our backend."""
    secret = os.getenv(OWNER_SECRET_ENV, "").strip()
    if not secret or not str(url).startswith("https://mist-ai.fly.dev/"):
        return headers
    return {**(headers or {}), "X-Mist-Owner": secret}


# ── API CONFIGURATION ─────────────────────────────────────────────────────────
PRIMARY_API = "https://api.mistai.org/api/v1/chat"
FALLBACK_API = "https://mist-ai.fly.dev/api/v1/chat"
# The desktop is configured around the Flask backend by default. Direct mode
# remains opt-in for deployments that have explicitly verified their API's
# structured agent-mode contract.
API_MODE = "backend"  # "direct_api" or "backend"

# The models sent to the backend. There is no picker: every LLM call --
# agent, planner, conversation router, hotkey lookup -- tries
# model_chain(Api.current_model()), i.e. Nova, then Flux once when the backend
# answers with an HTTP error. A saved profile "model" value is never read.
# Vision stays on Cohere (screen.py CohereVision), never one of these.
MODEL_CHOICES = ("gemini", "mistral")   # ids sent to the backend; first = default
# Names for log lines (and live_checks --model); never shown in the UI.
MODEL_LABELS = {"gemini": "Nova", "mistral": "Flux"}
DEFAULT_MODEL = "gemini"
AGENT_MODEL = DEFAULT_MODEL  # alias used by tools/run_scenarios.py
# Conversation layer (core/conversation.py): timeout of the chat-or-task
# routing call (primary URL only, no fallback). No answer by then = a second
# call beside it for CHAT_RETRY_TIMEOUT more; neither answers = decided locally
# (action-like -> the agent, else a short "slow right now" reply). Other
# failures route to the agent.
CHAT_TIMEOUT = 5
CHAT_RETRY_TIMEOUT = 8


# -- model chain (every backend LLM call) ---------------------------------------

def model_chain(model):
    """The models one LLM call may try, in order: ``model`` (if it is one of
    MODEL_CHOICES, else DEFAULT_MODEL), then every other choice. Never an id
    outside MODEL_CHOICES. Nova picked: ("gemini", "mistral")."""
    first = str(model or "").strip().lower()
    if first not in MODEL_CHOICES:
        first = DEFAULT_MODEL
    return (first,) + tuple(m for m in MODEL_CHOICES if m != first)


def model_failover_line(label, model, status, next_model):
    """The fixed log line when a model's HTTP error hands the call to the next
    model: labels and the status code only, never the body or URL."""
    return (f"[{label}] {MODEL_LABELS.get(model, model)} HTTP {status}, "
            f"trying {MODEL_LABELS.get(next_model, next_model)}")


# ============================================================
# PROVIDER HEALTH (failure categories, key breaker, all-failed)
# ============================================================
# A provider is one route of the model chain: a model at the primary URL
# ("Nova", "Flux") or at the fallback URL ("Nova (fallback URL)"). Every LLM
# call site (agent, planner/router, hotkey) logs a failed route with a
# category (key rejected 401/403, rate limit 429, server error 5xx, timeout,
# network, HTTP error), never a key, URL or body. A route that rejected the
# key is skipped for the rest of the session (logged once; a new key in
# Settings clears it). A 5xx from the first route is retried once after
# SERVER_RETRY_BACKOFF_S before the next route. When every route failed the
# user hears MODEL_SERVICE_DOWN_SPEECH (KEY_REJECTED_SPEECH when every one
# rejected the key); the network sentence stays for network failures.

SERVER_RETRY_BACKOFF_S = 1.0
MODEL_SERVICE_DOWN_SPEECH = "My model service isn't answering. Try again in a minute."
KEY_REJECTED_SPEECH = ("My model service rejected the API key. Check the key in Settings, "
                       "then try again.")


def provider_name(model, fallback_url=False):
    name = MODEL_LABELS.get(model, model)
    return f"{name} (fallback URL)" if fallback_url else name


def failure_kind(status=None, exc=None):
    """The category of one failed call: "key rejected", "rate limit",
    "server error", "timeout", "network" or "HTTP error"."""
    if exc is not None:
        import requests as _rq

        if isinstance(exc, (_rq.exceptions.Timeout, TimeoutError)):
            return "timeout"
        return "network"
    if status in (401, 403):
        return "key rejected"
    if status == 429:
        return "rate limit"
    if isinstance(status, int) and 500 <= status < 600:
        return "server error"
    return "HTTP error"


class ProviderHealth:
    """Session-wide: which routes rejected the key (skipped from then on)."""

    def __init__(self):
        self._rejected = set()
        self._lock = threading.Lock()

    def skip(self, name):
        with self._lock:
            return name in self._rejected

    def failed(self, label, name, status=None, exc=None):
        """Log one failed route with its category; a key rejection also
        benches the route for the session (said once). Returns the kind."""
        kind = failure_kind(status, exc)
        code = f" ({status})" if status else ""
        text = {"key rejected": f"rejected the key{code}",
                "rate limit": f"is rate limited{code}",
                "server error": f"had a server error{code}",
                "timeout": "timed out",
                "network": "could not be reached (network)"}.get(kind, f"failed{code}")
        new = False
        if kind == "key rejected":
            with self._lock:
                new = name not in self._rejected
                self._rejected.add(name)
        print(f"[{label}] {name} {text}"
              + (" -- skipped for the rest of this session" if new else ""))
        return kind

    def reset(self):
        with self._lock:
            self._rejected.clear()


PROVIDERS = ProviderHealth()


def all_failed_speech(kinds):
    """What the user hears when every route failed (kinds: their failure
    categories, in order). KEY_REJECTED_SPEECH when every route rejected the
    key; MODEL_SERVICE_DOWN_SPEECH when any had a server error or rejected the
    key, or nothing could be tried; "" otherwise (rate limits or another HTTP
    error: the backend's own message, describe_api_error; a network failure:
    the network sentence)."""
    kinds = [k for k in kinds if k]
    if not kinds:
        return MODEL_SERVICE_DOWN_SPEECH
    if any(k in ("network", "timeout") for k in kinds):
        return ""
    if all(k == "key rejected" for k in kinds):
        return KEY_REJECTED_SPEECH
    if any(k in ("server error", "key rejected") for k in kinds):
        return MODEL_SERVICE_DOWN_SPEECH
    return ""


def provider_chain_line(api_manager):
    """One startup line: the routes in order and whether each is configured
    (names and yes/no only, never the key or a URL)."""
    try:
        key = bool(getattr(api_manager, "has_key", False))
        fallback = bool(api_manager.get_fallback_url())
    except Exception:
        key, fallback = False, False
    chain = model_chain(DEFAULT_MODEL)
    parts = [f"{provider_name(chain[0])} (primary URL, key {'yes' if key else 'no'})",
             f"{provider_name(chain[0], True)} ({'configured' if fallback else 'not configured'})"]
    parts += [f"{provider_name(m)} (primary URL)" for m in chain[1:]]
    return "[Models] provider chain: " + " > ".join(parts)


# ============================================================
# ROUTER TIMEOUT
# ============================================================

def chat_timeout():
    """MISTAI_CHAT_TIMEOUT seconds for the routing call (read at call time;
    default CHAT_TIMEOUT, clamped to 1-30; bad input = the default)."""
    try:
        value = float(os.environ.get("MISTAI_CHAT_TIMEOUT", "") or CHAT_TIMEOUT)
    except ValueError:
        return CHAT_TIMEOUT
    return min(30.0, max(1.0, value)) if value == value else CHAT_TIMEOUT


# ============================================================
# LISTENING LOOP AND PUSH-TO-TALK TIMING
# ============================================================

# Push-to-talk listening (Api._listen_once(ptt=True)), on its own recognizer;
# every other listen keeps the shared recognizer's 1.0s pause and 15s limit.
# A press may pause longer mid-sentence and talk longer. MISTAI_CONFIRM_LISTEN's
# "ptt" and "lead" may reuse a press's noise threshold until it is this old.
PTT_PAUSE_THRESHOLD = 2.0
PTT_PHRASE_TIME_LIMIT = 30
PTT_THRESHOLD_MAX_AGE = 600

# How a press tells speech from the room (core/stt.py PressRecognizer): the voice
# detector looks at the last PTT_VOICE_WINDOW_S every PTT_VOICE_EVERY_S.
PTT_VOICE_WINDOW_S = 2.5
PTT_VOICE_EVERY_S = 0.25
# Until the detector is loaded, loudness decides, from the recording itself: the level the quietest PTT_ROOM_SHARE of the last
# PTT_ROOM_WINDOW_S stays under is the room (music included; speech has gaps), and
# speech is PTT_SPEECH_RATIO times louder. A low share: over uneven music a clip
# may run on (a second press ends it), but words are not cut off. Never under PTT_SPEECH_MIN. The first
# PTT_SETTLE_S (a mic fading in) never counts as the room.
PTT_ROOM_WINDOW_S = 4.0
PTT_ROOM_SHARE = 0.05
PTT_SPEECH_RATIO = 1.6
PTT_SPEECH_MIN = 200
PTT_SETTLE_S = 0.5
# A microphone that has just opened may send nothing (Bluetooth: up to 2 s) and
# then digital silence. It counts as live at its first sound, or after this
# much digital silence (a muted microphone).
PTT_LIVE_SILENCE_S = 0.5

# Every listen (Api keep_whole_speech): a sound this long counts as speech.
# The library's 0.3s drops short words such as "no".
SPEECH_PHRASE_THRESHOLD = 0.1

# Wake-loop energy threshold (core/wake_calibration.py). The threshold is
# fixed between calibrations. A calibration outside [MIN, MAX] is clamped and
# retried once. MIN keeps hum from opening clips; MAX only catches a
# calibration taken over speech or music. Real rooms have calibrated at 217
# and 668, so MAX leaves headroom above that.
WAKE_ENERGY_MIN = 60
WAKE_ENERGY_MAX = 1500
WAKE_RECAL_IDLE_S = 90         # re-calibrate after this long with no clip
WAKE_RECAL_AFTER_FAILURES = 3  # ... or after this many untranscribable clips in a row
WAKE_RECAL_RETRY_S = 30        # one retry this long after an out-of-band result
# A recalibration forced by untranscribed clips (noise opened them) may raise
# the threshold freely but lower it only slowly (at most WAKE_RECOVER_STEP of
# the current one per calibration) and never below WAKE_FLOOR_SHARE of the
# startup calibration. Real log: 311 -> 243 -> 211 -> 186, each after noise.
WAKE_FLOOR_SHARE = 0.75
WAKE_RECOVER_STEP = 0.10
# "[Wake] N clips sent this session" every this many clips sent to speech-to-text.
WAKE_CLIPS_LOG_EVERY = 10

# ============================================================
# TALK SHORTCUT
# ============================================================
# Settings > Voice & Listening "Talk shortcut": one global key combination
# (Windows RegisterHotKey, live_state TALK SHORTCUT HOTKEY) that does exactly
# what the Talk button does. Saved as text ("alt+m", or "off") in the
# user_profile row TALK_SHORTCUT_KEY. Pure: parsing, labels and validation.

TALK_SHORTCUT_KEY = "talk_shortcut"
TALK_SHORTCUT_DEFAULT = "alt+m"
TALK_SHORTCUT_OFF = "off"
TALK_SHORTCUT_HINT = "A global shortcut takes that key combination from other apps that use it."
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_SHORTCUT_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT,
                  "shift": MOD_SHIFT, "win": MOD_WIN, "windows": MOD_WIN, "meta": MOD_WIN,
                  "super": MOD_WIN, "cmd": MOD_WIN}
_MOD_ORDER = (("ctrl", MOD_CONTROL), ("alt", MOD_ALT), ("shift", MOD_SHIFT), ("win", MOD_WIN))
# Combinations Windows or nearly every app depends on (canonical form).
_RESERVED_SHORTCUTS = {
    "ctrl+alt+delete": "Ctrl+Alt+Del belongs to Windows.",
    "ctrl+shift+escape": "Ctrl+Shift+Esc opens Task Manager.",
    "alt+f4": "Alt+F4 closes windows.",
    "alt+tab": "Alt+Tab switches windows.",
    "alt+escape": "Alt+Esc switches windows.",
    "ctrl+escape": "Ctrl+Esc opens Start.",
    "alt+space": "Alt+Space opens the window menu.",
    "ctrl+alt+tab": "Ctrl+Alt+Tab switches windows.",
}
_RESERVED_CTRL_LETTERS = "acvxzyspfnowtr"     # copy, paste, undo, save, find, new, close...


def parse_shortcut(text):
    """(modifier flags, key name) for "alt+m" / "Ctrl + Shift + F5", else
    None. Keys: a-z, 0-9, f1-f24, and the named keys of _SHORTCUT_VK."""
    parts = [p.strip().lower() for p in str(text or "").replace(" ", "").split("+")]
    if not parts or not all(parts):
        return None
    mods, key = 0, None
    for part in parts:
        if part in _SHORTCUT_MODS:
            mods |= _SHORTCUT_MODS[part]
        elif key is None:
            key = {"esc": "escape", "del": "delete", "return": "enter"}.get(part, part)
        else:
            return None                      # two non-modifier keys
    if key is None or shortcut_vk(key) is None:
        return None
    return mods, key


_SHORTCUT_VK = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "delete": 0x2E,
                "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}


def shortcut_vk(key):
    """The Windows virtual-key code for a key name, else None."""
    key = str(key or "").lower()
    if len(key) == 1 and ("a" <= key <= "z" or "0" <= key <= "9"):
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return 0x70 + int(key[1:]) - 1
    return _SHORTCUT_VK.get(key)


def shortcut_text(mods, key):
    """The canonical saved form: "ctrl+alt+m"."""
    return "+".join([name for name, flag in _MOD_ORDER if mods & flag] + [str(key).lower()])


def shortcut_label(text):
    """"Alt+M" for display; "Off" for off; "" for anything unparsable."""
    if str(text or "").strip().lower() == TALK_SHORTCUT_OFF:
        return "Off"
    parsed = parse_shortcut(text)
    if not parsed:
        return ""
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win",
             "escape": "Esc", "delete": "Del", "pageup": "PgUp", "pagedown": "PgDn"}
    return "+".join(names.get(p, p.upper() if len(p) <= 3 else p.capitalize())
                    for p in shortcut_text(*parsed).split("+"))


def validate_shortcut(text):
    """(canonical text, None) when ``text`` may be the Talk shortcut, else
    (None, a one-line reason). Needs a modifier plus one key; refuses the
    Windows key, combinations Windows or common apps depend on, and Shift
    alone with a letter or digit (that is typing)."""
    parsed = parse_shortcut(text)
    if not parsed:
        return None, "Press a modifier (Ctrl, Alt or Shift) plus one letter, digit or F-key."
    mods, key = parsed
    if mods & MOD_WIN:
        return None, "Windows-key shortcuts belong to Windows."
    if not mods:
        return None, "Add Ctrl, Alt or Shift: a single key would stop working everywhere else."
    canon = shortcut_text(mods, key)
    if canon in _RESERVED_SHORTCUTS:
        return None, _RESERVED_SHORTCUTS[canon]
    if mods == MOD_SHIFT and (len(key) == 1 or key in ("space", "enter", "tab")):
        return None, "Shift alone with that key is typing; add Ctrl or Alt."
    if mods == MOD_CONTROL and len(key) == 1 and key in _RESERVED_CTRL_LETTERS:
        return None, f"Ctrl+{key.upper()} is used by almost every app."
    if mods == MOD_CONTROL and key in ("enter", "tab", "space", "escape", "delete"):
        return None, f"Ctrl+{shortcut_label(canon).split('+')[-1]} is used by many apps."
    return canon, None


def saved_shortcut(raw):
    """The saved row as a usable value: a valid combination, "off", or the
    default for anything missing or no longer valid."""
    value = str(raw or "").strip().lower()
    if value == TALK_SHORTCUT_OFF:
        return TALK_SHORTCUT_OFF
    canon, _why = validate_shortcut(value) if value else (None, None)
    return canon or TALK_SHORTCUT_DEFAULT


# ============================================================
# TITLE DASHES
# ============================================================

_TITLE_DASHES = str.maketrans({"—": "-", "–": "-"})


# ============================================================
# WINDOW TITLE NORMALIZATION
# ============================================================

def normalize_window_title(text):
    """A window title for loose comparison: em/en dashes as '-', spaces
    collapsed, trailing separators trimmed. A title quoted back after being
    cut ('Page title —' -> 'Page title -') then still matches the real
    'Page title — Mozilla Firefox'."""
    t = " ".join(str(text or "").translate(_TITLE_DASHES).split())
    return t.rstrip(" -|:·•").strip()


# ============================================================
# YES AND NO PATTERNS
# ============================================================

_ANSWER_NO_RX = re.compile(r"\b(no|nope|nah|not|don't|do not|cancel|stop|abort|never mind)\b")
_ANSWER_YES_RX = re.compile(r"\b(yes|yeah|yep|confirm|confirmed|sure|proceed)\b")


# ============================================================
# CONFIRMATION ANSWERS
# ============================================================

def confirmation_answer(answer, extra_yes=()):
    """A confirmation answer as "yes", "no" or "unclear". A no word always
    wins ("not sure" is a no); yes words match as whole words; an empty
    answer, or one with neither, is unclear. extra_yes: more whole yes words
    for a question that invites them ("continue")."""
    text = " ".join(str(answer or "").lower().split())
    if not text:
        return "unclear"
    if _ANSWER_NO_RX.search(text):
        return "no"
    words = set(re.findall(r"[a-z']+", text))
    if (_ANSWER_YES_RX.search(text) or "do it" in text or "go ahead" in text
            or words & set(extra_yes)):
        return "yes"
    return "unclear"


# A pending action's confirmation is approved only by a short, explicit yes:
# the WHOLE answer is the yes list's words (+ "do it" / "go ahead") and a
# little politeness, at most STRICT_YES_MAX_WORDS words, no question mark.
# "yes but...", "do it later", "sure, after lunch" and questions are not yes.
STRICT_YES_MAX_WORDS = 4
_STRICT_YES_CORE = frozenset({"yes", "yeah", "yep", "confirm", "confirmed", "sure", "proceed"})
_STRICT_YES_FILLER = frozenset({"please", "mist", "thanks", "thank", "you"})


# Title: classify a confirmation answer strictly
def strict_confirmation(answer, extra_yes=()):
    """"yes" | "no" | "other" | "unclear" for a pending action's
    confirmation. A no word anywhere (as confirmation_answer) = "no"; a
    short whole-message yes = "yes"; nothing said = "unclear" (asked once
    more); anything else = "other": the action is cancelled and the message
    is handled as a new request."""
    raw = " ".join(str(answer or "").split())
    text = raw.lower()
    if not re.search(r"[a-z0-9]", text):
        return "unclear"
    if _ANSWER_NO_RX.search(text):
        return "no"
    if "?" in raw:
        return "other"
    words = re.findall(r"[a-z0-9']+", text)
    if not words or len(words) > STRICT_YES_MAX_WORDS:
        return "other"
    rest = re.sub(r"\b(?:do it|go ahead)\b", " ", " ".join(words))
    phrase = rest != " ".join(words)
    left = rest.split()
    core = _STRICT_YES_CORE | {str(w).lower() for w in extra_yes}
    if all(w in core or w in _STRICT_YES_FILLER for w in left) and (
            phrase or any(w in core for w in left)):
        return "yes"
    return "other"


# ============================================================
# VOICE, APPS AND ENTER RULES
# ============================================================

EDGE_TTS_VOICE = {
    "male": "en-US-GuyNeural",
    "female": "en-US-AriaNeural",
    # "none" used to be AriaNeural, i.e. "no preference" silently meant the
    # female voice. Neutral now maps to a distinct third voice.
    "none": "en-US-ChristopherNeural",
}
# The gender-address values the profile may hold ("user_gender").
GENDER_CHOICES = tuple(EDGE_TTS_VOICE)
DEFAULT_GENDER = "none"

# Settings > Voice & Listening > Voice (user_profile rows tts_voice, tts_rate,
# tts_pitch). An empty voice keeps the Gender mapping above, so a user who
# never picks one hears exactly what they heard before. Rate is a percent,
# pitch is in Hz, both clamped; edge-tts takes them as "+N%" / "+NHz".
VOICE_KEY, VOICE_RATE_KEY, VOICE_PITCH_KEY = "tts_voice", "tts_rate", "tts_pitch"
VOICE_RATE_MIN, VOICE_RATE_MAX, VOICE_RATE_DEFAULT = -30, 20, 0
VOICE_PITCH_MIN, VOICE_PITCH_MAX, VOICE_PITCH_DEFAULT = -20, 20, 0
VOICE_NAME_MAX = 80
# The line Preview says, through the normal speech path.
VOICE_PREVIEW_LINE = "Hi, I'm Mist. This is how I'll sound when I answer you."
# Known conversational edge-tts voices, used when the full list cannot be
# fetched (offline, blocked network). Name, gender, style tags.
FALLBACK_VOICES = (
    ("en-GB-OliverNeural", "Male", ("General",)),
    ("en-GB-RyanNeural", "Male", ("Friendly", "Positive")),
    ("en-GB-SoniaNeural", "Female", ("Friendly", "Positive")),
    ("en-GB-LibbyNeural", "Female", ("General",)),
    ("en-US-AndrewNeural", "Male", ("Warm", "Confident", "Authentic", "Honest")),
    ("en-US-BrianNeural", "Male", ("Approachable", "Casual", "Sincere")),
    ("en-US-AvaNeural", "Female", ("Expressive", "Caring", "Pleasant", "Friendly")),
    ("en-US-EmmaNeural", "Female", ("Cheerful", "Clear", "Conversational")),
    ("en-US-ChristopherNeural", "Male", ("Reliable", "Authority")),
    ("en-US-GuyNeural", "Male", ("Passion",)),
    ("en-US-AriaNeural", "Female", ("Positive", "Confident")),
    ("en-US-JennyNeural", "Female", ("Friendly", "Considerate", "Comfort")),
    ("en-AU-WilliamNeural", "Male", ("General",)),
    ("en-AU-NatashaNeural", "Female", ("General",)),
    ("en-IE-ConnorNeural", "Male", ("General",)),
)
_VOICE_NAME_RX = re.compile(r"^[a-z]{2,3}-[A-Z]{2,}(?:-[A-Za-z]+)?-[A-Za-z0-9]+Neural$")


# True when a string has the shape of an edge-tts voice name (en-GB-OliverNeural)
def voice_name_ok(name):
    """Shape only (no network): language-REGION-NameNeural, at most
    VOICE_NAME_MAX chars. Whether the service knows it is checked elsewhere."""
    s = str(name or "").strip()
    return 0 < len(s) <= VOICE_NAME_MAX and bool(_VOICE_NAME_RX.match(s))


# An int clamped to [low, high]; anything unreadable is the default
def clamp_int(value, low, high, default=0):
    """Accepts ints, floats and strings such as "-8", "-8%", "+5Hz"."""
    try:
        s = str(value).strip().rstrip("%").replace("Hz", "").replace("hz", "")
        n = int(round(float(s)))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(low, min(high, n))

TRACKED_APPS = [
    "chrome",
    "firefox",
    "edge",
    "opera",
    "brave",
    "discord",
    "slack",
    "teams",
    "zoom",
    "spotify",
    "vlc",
    "vscode",
    "code",
    "pycharm",
    "sublime",
    "notepad++",
    "notepad",
    "excel",
    "word",
    "powerpoint",
    "outlook",
    "explorer",
    "steam",
    "epic",
    "obs",
    "audacity",
    "cmd",
    "powershell",
    "wt",
    "photoshop",
    "figma",
    "telegram",
    "calculator",
    "paint",
]

# Apps where Enter can send, post, submit or run something the user cannot
# take back: browsers, messaging, mail, terminals. press_key('enter') there
# always asks first, even in an app the phase opened (ToolRegistry).
ENTER_CONFIRM_APPS = (
    "chrome", "firefox", "edge", "msedge", "opera", "brave", "vivaldi", "iexplore", "browser",
    "discord", "slack", "teams", "telegram", "zoom", "whatsapp", "signal", "skype",
    "messenger", "phonelink",
    "outlook", "thunderbird", "mail", "hxoutlook", "mailspring",
    "windowsterminal", "terminal", "wt", "openconsole", "conhost", "cmd", "powershell", "pwsh",
)

# MistAI's own UI host (pywebview -> WebView2) and this process are never
# "user apps"; "edge" substring-matches msedgewebview2.
_SELF_PROCESS_NAMES = {"msedgewebview2"}


# ============================================================
# ENVIRONMENT FLAGS
# ============================================================

def env_flag(name, default):
    """Boolean environment switch: 1/true/yes/on or 0/false/no/off; anything
    else (including unset) means ``default``."""
    v = os.environ.get(name, "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    return default


# -- Log content ---------------------------------------------------------------
# Logs are content-free by default: thinking, typed text, heard words,
# on-screen text, queries and window titles print as lengths. A dev run can
# set MISTAI_VERBOSE_LOGS=1 for full text; a built app (sys.frozen) never does.


# ============================================================
# VERBOSE BANNER STATE
# ============================================================

_verbose_banner_shown = False


# ============================================================
# VERBOSE LOGS FLAG
# ============================================================

def verbose_logs():
    """MISTAI_VERBOSE_LOGS, read at call time; always off when frozen. The
    first True in a process prints a banner."""
    global _verbose_banner_shown
    if getattr(sys, "frozen", False) or not env_flag("MISTAI_VERBOSE_LOGS", False):
        return False
    if not _verbose_banner_shown:
        _verbose_banner_shown = True
        print("verbose logs: on, logs contain content")
    return True


# ============================================================
# VERBOSE BANNER AND READ TRACING
# ============================================================

def announce_verbose_logs():
    """Called once when the Api starts: prints the banner up front when the
    flag is on (still once per process), instead of at the first log line."""
    verbose_logs()


def trace_reads_enabled():
    """MISTAI_TRACE_READS=1 (read_screen_text logs vision next to UIA text);
    always off when frozen."""
    return not getattr(sys, "frozen", False) and os.environ.get("MISTAI_TRACE_READS") == "1"


# ============================================================
# CONTENT-FREE LOG TEXT
# ============================================================

def log_text(text, limit=None, unit="chars"):
    """A log's view of content: repr(text[:limit]) under verbose_logs(), else
    its length in chars or words."""
    text = "" if text is None else str(text)
    if verbose_logs():
        return repr(text[:limit] if limit else text)
    n = len(text.split()) if unit == "words" else len(text)
    return f"<{n} {unit}>"


# Title: a log's view of an exception (type and status code only)
def log_error(exc):
    """An exception for a log line: its type and HTTP status code when it
    has one ("ApiError (HTTP 429)"); its message (which can echo a request,
    a page, a screen read, a window title or a path) only under
    verbose_logs(), cut at 300 chars."""
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    label = f"{name} (HTTP {status})" if isinstance(status, int) else name
    if verbose_logs():
        return f"{label}: {str(exc)[:300]}"
    return label


# ============================================================
# LOGGED PARAMETERS AND KEYS
# ============================================================

# The step log never shows content (message text, contact names, typed text,
# queries, URLs, window titles). Only these actions' parameters are printed;
# keys print only as named keys or modifier combinations (_loggable_keys).
LOGGED_PARAM_ACTIONS = frozenset({"open_app", "switch_app", "scroll", "brightness_set"})
KEY_ACTIONS = frozenset({"press_key", "browser_press_key", "hotkey"})
_LOG_MODIFIERS = frozenset({"ctrl", "control", "alt", "shift", "win", "windows", "cmd", "meta"})
_LOG_NAMED_KEYS = frozenset(
    {"enter", "return", "tab", "escape", "esc", "delete", "del", "backspace", "space",
     "up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright",
     "home", "end", "pageup", "pagedown", "pgup", "pgdn", "insert"}
    | {f"f{n}" for n in range(1, 25)})


# ============================================================
# LOGGABLE KEY NAMES
# ============================================================

def _loggable_keys(param):
    """A named key, or a combination with a modifier whose other parts are
    named keys or single characters. A bare letter or digit is not."""
    parts = [p.strip().lower() for p in str(param or "").split("+")]
    if not parts or any(not p for p in parts):
        return False
    if len(parts) == 1:
        return parts[0] in _LOG_NAMED_KEYS
    return (any(p in _LOG_MODIFIERS for p in parts)
            and all(p in _LOG_MODIFIERS or p in _LOG_NAMED_KEYS or len(p) == 1
                    for p in parts))


# ============================================================
# STEP PARAMETER LOGGING
# ============================================================

def step_param_for_log(action, param):
    """The step log's view of a parameter: printed only for LOGGED_PARAM_ACTIONS
    and loggable keys, else its length; an empty parameter is ''."""
    text = str(param or "")
    if not text:
        return "''"
    if action in LOGGED_PARAM_ACTIONS or (action in KEY_ACTIONS and _loggable_keys(text)):
        return repr(text[:60])
    return f"<{len(text)} chars>"


# ============================================================
# RESTORE AND VISION GATING FLAGS
# ============================================================

def restore_after_task_enabled():
    """Bring MistAI's minimized window back (without taking focus) when an
    agent task ends. On by default; MISTAI_RESTORE_AFTER_TASK=0 turns it off.
    Read at call time."""
    return env_flag("MISTAI_RESTORE_AFTER_TASK", True)


def vision_gating_enabled():
    """Gated screen-context reads in AgentLoop. On by default;
    MISTAI_VISION_GATING=0 turns it off (read per phase, so a harness can A/B)."""
    return env_flag("MISTAI_VISION_GATING", True)


# Title: pause a task when the user uses the mouse or keyboard (default on)
def input_pause_enabled():
    """MISTAI_INPUT_PAUSE=0 turns it off; an unattended run never pauses,
    since nobody could say "continue". Esc twice stops the task either way."""
    return env_flag("MISTAI_INPUT_PAUSE", True) and not unattended_mode()


# ============================================================
# LAZY VISION MODE
# ============================================================

def lazy_vision_mode():
    """MISTAI_LAZY_VISION: how a phase's first screen read is done. 2 (default)
    = "no first read": title + Open apps only (no UIA walk, no vision); 1 =
    title + Open apps + a time-boxed UIA summary; 0/off = normal (vision)."""
    v = os.environ.get("MISTAI_LAZY_VISION", "").strip()
    if v == "2":
        return 2
    flag = env_flag("MISTAI_LAZY_VISION", None)
    return 2 if flag is None else (1 if flag else 0)


# ============================================================
# BATCHING, SINGLE-SHOT AND READ FLAGS
# ============================================================

# Batched steps: one model reply may carry a short "steps" list of these
# predictable input actions; each still runs through the full per-step path.
BATCHABLE_ACTIONS = frozenset({"open_app", "switch_app", "type_text", "press_key", "hotkey"})
BATCH_MAX_STEPS = 4

# Key combos that usually open a dialog or a new window (save / save as, open,
# print, new window, F12-style save-as, the menu keys; also any alt+<letter>
# menu): a batch ends after one, and its observation says whether a window
# appeared. Keys, not apps: what follows depends on what is on screen.
DIALOG_KEYS = frozenset({
    "ctrl+s", "ctrl+shift+s", "ctrl+o", "ctrl+p", "ctrl+n", "ctrl+shift+n",
    "f12", "alt", "f10",
})
# The dialog keys that open a file (save / open) dialog, and that dialog's
# window class. Inside such a dialog the agent's own key opened (same process,
# it appeared after the key), these single keys are part of the flow and skip
# confirmation (Delete only while typing in one of its edit boxes).
FILE_DIALOG_KEYS = frozenset({"ctrl+s", "ctrl+shift+s", "ctrl+o", "f12"})
DIALOG_WINDOW_CLASS = "#32770"
OWN_DIALOG_KEYS = frozenset({"enter", "return", "escape", "esc", "delete", "del"})
# save_file_as: a new Save As dialog is in front before its file-name box is in
# the accessibility tree (real runs: the first look found nothing, a look a
# step later found it). Look again for up to this long, every SAVE_BOX_POLL_S.
SAVE_NAME_BOX_WAIT_S = 3.0
SAVE_BOX_POLL_S = 0.1
# Keypad buttons are often named by the word, not the glyph (Windows
# Calculator: "Seven", "Plus", "Equals"). uia_click tries this name once, by
# exact match, when a one-character target found nothing.
SPELLED_KEY_NAMES = {
    "0": "Zero", "1": "One", "2": "Two", "3": "Three", "4": "Four",
    "5": "Five", "6": "Six", "7": "Seven", "8": "Eight", "9": "Nine",
    "+": "Plus", "-": "Minus", "*": "Multiply by", "×": "Multiply by",
    "/": "Divide by", "÷": "Divide by", "=": "Equals", ".": "Decimal separator",
}


def spelled_key_name(target):
    """The spelled-out button name for a one-character key target, or ''."""
    return SPELLED_KEY_NAMES.get(str(target or "").strip(), "")


def normalized_keys(param):
    """'Ctrl + S' -> 'ctrl+s' ('+' alone stays the plus key)."""
    text = str(param or "").strip().lower()
    parts = [p.strip() for p in text.split("+") if p.strip()]
    return "+".join(parts) if parts else text


def opens_dialog(action, param):
    """Whether a press_key/hotkey step is a DIALOG_KEYS combo or alt+<letter>."""
    if action not in ("press_key", "hotkey"):
        return False
    keys = normalized_keys(param)
    return keys in DIALOG_KEYS or bool(re.fullmatch(r"alt\+[a-z]", keys))


def single_shot_enabled():
    """MISTAI_SINGLE_SHOT (default on since 2026-12-06; 0 = off): the router
    also says whether a task is one deliverable; only its explicit yes for
    that same message skips the planning call (anything else plans as
    before). Real logs: planning calls of 3-5 s that returned 1 node."""
    return env_flag("MISTAI_SINGLE_SHOT", True)


def router_via_agent():
    """MISTAI_ROUTER_VIA_AGENT (default on since 2026-12-26; 0 = the plain
    message form): router, planner and other small calls use the agent
    request form ("mode": "agent", "system", "messages"). Same prompts and
    schemas; failures fail closed. Real logs: the message form (web-chat
    prompt, long thinking) took a median 3.6 s and ran into the router's 5 s
    limit on 1 message in 5; agent steps with far longer prompts took 1.9 s."""
    return env_flag("MISTAI_ROUTER_VIA_AGENT", True)


def batch_steps_enabled():
    """MISTAI_BATCH_STEPS (default on): accept a reply's "steps" list
    (BATCHABLE_ACTIONS, at most BATCH_MAX_STEPS). 0 = one action per reply."""
    return env_flag("MISTAI_BATCH_STEPS", True)


def uia_first_enabled():
    """MISTAI_UIA_FIRST (default on): in a native window whose accessibility
    text is sufficient, read_screen_text and the per-step screen context use
    that text alone, with no vision call. 0 = vision beside the text, as before."""
    return env_flag("MISTAI_UIA_FIRST", True)


def window_events_enabled():
    """MISTAI_WINDOW_EVENTS (default on; for tests and rollback only, no
    setting): the WinEvent hook (core/live_state.py WINDOW EVENTS) that lets
    settles end early and an expired screen cache be reused when nothing
    changed. 0 = no hook: the fixed waits and the 30 s expiry, as before."""
    return env_flag("MISTAI_WINDOW_EVENTS", True)


# Floating orb (core/floating_orb.py): window sides in logical px (scaled by
# the monitor DPI) per state, and the flat frosted-glass tint of its page.
ORB_SIZE_BIG = 82        # idle, listening (at home)
ORB_SIZE_MEDIUM = 70     # thinking, moving, speaking
ORB_SIZE_SMALL = 28      # docked beside the window or element the task works in
ORB_TINT = {
    "center": "rgba(238,252,255,.84)",
    "mid": "rgba(168,222,238,.445)",     # at 58%
    "edge": "rgba(105,165,225,.265)",
    "border": "rgba(235,252,255,.65)",
    "glow": "rgba(130,220,240,.35)",
}


# ============================================================
# ORB SIZES
# ============================================================

def orb_sizes():
    """(big, medium, small) logical px: MISTAI_ORB_SIZES="big,med,small", read
    at call time; three whole numbers 12..400 with big >= med >= small, else
    the defaults above."""
    raw = os.environ.get("MISTAI_ORB_SIZES", "").strip()
    default = (ORB_SIZE_BIG, ORB_SIZE_MEDIUM, ORB_SIZE_SMALL)
    if not raw:
        return default
    try:
        sizes = tuple(int(v) for v in raw.split(","))
    except ValueError:
        return default
    if len(sizes) != 3 or not all(12 <= v <= 400 for v in sizes) or not (
            sizes[0] >= sizes[1] >= sizes[2]):
        return default
    return sizes


# ============================================================
# ORB BACKGROUND
# ============================================================

def orb_background():
    """The orb window's solid colour: ORB_TINT's edge colour over near-black,
    so any pixel the page has not painted yet looks like the disc's rim."""
    import re as _re

    r, g, b, a = (float(v) for v in _re.findall(r"[\d.]+", ORB_TINT["edge"]))
    return "#%02x%02x%02x" % tuple(round(a * c + (1 - a) * d) for c, d in ((r, 5), (g, 8), (b, 15)))


# ============================================================
# ORB DEBUG AND MOTION FLAGS
# ============================================================

def orb_debug_capture():
    """MISTAI_ORB_DEBUG_CAPTURE=1: leave the orb and panels capturable for
    screenshots. Ignored in a built app."""
    return not getattr(sys, "frozen", False) and env_flag("MISTAI_ORB_DEBUG_CAPTURE", False)


def orb_frame_stats():
    """MISTAI_ORB_FRAME_STATS=1: one numbers-only frame-timing line per orb
    flight. Ignored in a built app."""
    return not getattr(sys, "frozen", False) and env_flag("MISTAI_ORB_FRAME_STATS", False)


ORB_MOTIONS = ("lively", "calm")


# ============================================================
# ORB MOTION STYLE
# ============================================================

def orb_motion():
    """MISTAI_ORB_MOTION = lively (default: a springy flight with a small
    overshoot) | calm (critically damped, no overshoot), read at call time;
    anything else is the default."""
    v = os.environ.get("MISTAI_ORB_MOTION", "").strip().lower()
    return v if v in ORB_MOTIONS else "lively"


# ============================================================
# ENV-OR-SAVED SWITCHES
# ============================================================

def _env_or_saved(name, saved):
    """An env switch when set (1/0), else the saved Settings value ("on")."""
    flag = env_flag(name, None)
    return flag if flag is not None else str(saved or "").lower() == "on"


# ============================================================
# FLOATING ORB SWITCH -> FLIGHT, POINTER, IDLE DRIFT
# ============================================================
# One Settings switch, "Floating orb" (profile "floating_orb"), turns on the
# orb AND its three behaviors: following the task, pointing before clicks and
# idle drift. ``orb_on`` is that switch. The old per-behavior switches
# ("orb_flight", "orb_pointer", "orb_idle_drift" profile rows) are no longer
# read (left in the database untouched); their env flags stay as
# developer-only overrides that win over the switch.

def orb_flight_enabled(orb_on=False):
    """MISTAI_ORB_FLIGHT (developer override), else the Floating orb switch."""
    return _env_or_saved("MISTAI_ORB_FLIGHT", "on" if orb_on else "off")


def orb_panels_enabled(saved=None):
    """MISTAI_ORB_PANELS, else Settings "Task panels" (default off)."""
    return _env_or_saved("MISTAI_ORB_PANELS", saved)


def orb_pointer_enabled(orb_on=False):
    """MISTAI_ORB_POINTER (developer override), else the Floating orb switch.
    Acts only while flight is on too."""
    return _env_or_saved("MISTAI_ORB_POINTER", "on" if orb_on else "off")


def orb_idle_drift_enabled(orb_on=False):
    """MISTAI_ORB_IDLE_DRIFT (developer override), else the Floating orb switch."""
    return _env_or_saved("MISTAI_ORB_IDLE_DRIFT", "on" if orb_on else "off")


def browser_seed_profile_enabled(saved=None):
    """MISTAI_BROWSER_SEED_PROFILE, else Settings "Let Mist use sign-ins from
    my browser" (default off). Seeding also needs a supported browser chosen
    (core/browser_signins.py; today Firefox only)."""
    return _env_or_saved("MISTAI_BROWSER_SEED_PROFILE", saved)


# Settings > Browser sign-ins "Start Mist's browser early" (profile
# "browser_prestart", default off; MISTAI_BROWSER_PRESTART overrides): after
# launch, once MistAI has been idle for BROWSER_PRESTART_DELAY_S, its browser
# is started in the background, so the first browser step on a slow PC does
# not wait for Firefox (Api.prestart_browser_when_idle).
BROWSER_PRESTART_DELAY_S = 20


def browser_prestart_enabled(saved=None):
    """MISTAI_BROWSER_PRESTART, else the saved Settings value (default off)."""
    return _env_or_saved("MISTAI_BROWSER_PRESTART", saved)


PANEL_ANCHORS = ("top-right", "top-left", "top-center",
                 "bottom-right", "bottom-left")   # also the fallback order


# ============================================================
# PANEL ANCHOR OVERRIDE (DEVELOPER ONLY)
# ============================================================
# The task panels pick a random clear anchor per task (core/orb_behavior.py
# choose_panel_anchor). MISTAI_PANEL_ANCHOR pins one instead (developer
# override, read at call time). The old Settings preset ("panel_anchor") and
# saved drag positions ("panel_positions") are no longer read.

def panel_anchor_override():
    """MISTAI_PANEL_ANCHOR (top-right | top-left | top-center | bottom-right |
    bottom-left), or None when unset or invalid."""
    v = os.environ.get("MISTAI_PANEL_ANCHOR", "").strip().lower()
    return v if v in PANEL_ANCHORS else None


def panel_blur_enabled():
    """MISTAI_PANEL_BLUR (default off): try the Windows 11 DWM backdrop."""
    return env_flag("MISTAI_PANEL_BLUR", False)


def task_ack_enabled():
    """MISTAI_TASK_ACK: a voice task that reaches the agent gets a spoken
    "On it." first. On by default; read at call time."""
    return env_flag("MISTAI_TASK_ACK", True)


# The backend's request limits (characters): AgentLoop warns once when the
# system prompt or the message history passes 80% of them.
BACKEND_SYSTEM_LIMIT = 32_000
BACKEND_MESSAGES_LIMIT = 64_000
BACKEND_LIMIT_WARN_RATIO = 0.8


def skip_verified_read_enabled():
    """MISTAI_SKIP_VERIFIED_READ: in gated mode, the read right after a
    verified open_app/switch_app (that app in front) is title + Open apps
    instead of vision, once per phase. On by default; read at call time."""
    return env_flag("MISTAI_SKIP_VERIFIED_READ", True)


VISION_Y_NUDGE_DEFAULT = 30


# ============================================================
# VISION CLICK NUDGE
# ============================================================

def vision_y_nudge():
    """MISTAI_VISION_Y_NUDGE: pixels added to y for a vision-resolved click
    with y < 80 (click_handler._execute_click). Default 30 (unchanged
    behaviour); 0 turns it off; anything but a whole number >= 0 means the
    default. Read at call time."""
    v = os.environ.get("MISTAI_VISION_Y_NUDGE", "").strip()
    return int(v) if v.isdigit() else VISION_Y_NUDGE_DEFAULT


# ============================================================
# CONFIRMATION LISTEN SETTINGS
# ============================================================

CONFIRM_LISTEN_PROFILES = ("shared", "ptt", "lead")
CONFIRM_LEAD_IN_SECONDS = 0.4      # "lead": wait this long after TTS ends


# ============================================================
# CONFIRMATION LISTEN PROFILE
# ============================================================

def confirm_listen_profile():
    """MISTAI_CONFIRM_LISTEN: how voice confirmation and ask_user listens
    are set up, for a live A/B. "shared" (default) = unchanged; "ptt" = reuse
    push-to-talk's stored noise threshold when fresh, pause 1.0 s, phrase
    limit 8 s, timeout 10 s; "lead" = like shared, but wait 0.4 s after TTS
    ends and reuse a fresh stored threshold. Invalid -> "shared". Read at
    call time."""
    v = os.environ.get("MISTAI_CONFIRM_LISTEN", "").strip().lower()
    return v if v in CONFIRM_LISTEN_PROFILES else "shared"


# ============================================================
# RE-MINIMIZE AFTER CONFIRMATION
# ============================================================

def confirm_reminimize_enabled():
    """MISTAI_CONFIRM_REMINIMIZE: a confirmation prompt restores MistAI's
    window so its Yes/No buttons are visible, then minimizes it again once
    answered (so later screen reads see the app, not MistAI). On by default;
    read at call time."""
    return env_flag("MISTAI_CONFIRM_REMINIMIZE", True)


# ============================================================
# RECIPIENT MATCH LIMITS
# ============================================================

# quick_message recipient checks (Api._act_quick_message): vision is asked
# what the chat header / selected result shows, never told the expected
# name, and its answer is compared here.
RECIPIENT_FUZZY_MIN_LEN = 5        # compact length both names need for a fuzzy accept
RECIPIENT_FUZZY_RATIO = 0.85


# ============================================================
# PERSON NAME NORMALIZATION
# ============================================================

def normalize_person_name(name):
    """Casefolded, punctuation and symbols removed, whitespace collapsed."""
    s = unicodedata.normalize("NFKC", str(name or "")).casefold()
    s = "".join(" " if ch.isspace() else ch for ch in s
                if ch.isspace() or unicodedata.category(ch)[0] not in "PS")
    return " ".join(s.split())


# ============================================================
# RECIPIENT MATCH
# ============================================================

def recipient_match(seen, expected):
    """(matched, exact) for a name vision read against the intended
    recipient. exact: equal after normalize_person_name. Also accepted (not
    exact): equal with spaces removed, or, when both compact names have at
    least RECIPIENT_FUZZY_MIN_LEN characters, a difflib ratio of at least
    RECIPIENT_FUZZY_RATIO. Empty on either side never matches."""
    a, b = normalize_person_name(seen), normalize_person_name(expected)
    if not a or not b:
        return False, False
    if a == b:
        return True, True
    ca, cb = a.replace(" ", ""), b.replace(" ", "")
    if ca == cb:
        return True, False
    if (min(len(ca), len(cb)) >= RECIPIENT_FUZZY_MIN_LEN
            and difflib.SequenceMatcher(None, ca, cb).ratio() >= RECIPIENT_FUZZY_RATIO):
        return True, False
    return False, False


# ---- recipient_differs: is the name on screen not the requested one? ----
def recipient_differs(seen, expected):
    """True unless both names are the same after normalize_person_name with
    spaces removed (case, spaces and punctuation ignored). A close match
    from recipient_match (difflib) differs: it must be shown, never passed
    as the same person."""
    a = normalize_person_name(seen).replace(" ", "")
    b = normalize_person_name(expected).replace(" ", "")
    return not (a and a == b)


# ---- one chat, two names: a display name with a username beside it ----
# Vision puts the username on its own next line ("USERNAME | sam_k"), which a
# name on screen can't imitate; "Sam | Work" on one line stays one name.
_USERNAME_LINE = re.compile(r"USERNAME\s*[|:]\s*(.*)", re.IGNORECASE)


def shown_names(answer):
    """(name, username) of one chat from a vision answer; username "" when
    only one name was given. Any other shape stays one name, so it can't match
    by a part of it."""
    lines = [ln.strip() for ln in str(answer or "").splitlines() if ln.strip()]
    m = _USERNAME_LINE.match(lines[1]) if len(lines) == 2 else None
    if m and not _USERNAME_LINE.match(lines[0]):
        return lines[0], m.group(1).strip()
    return str(answer or ""), ""


def _cut_off(name):
    return str(name).rstrip().endswith(("...", "\u2026"))


def same_username(a, b):
    """The same username: only case and a leading @ are ignored ("sam_k" and
    "sam.k" are two people)."""
    a, b = (str(x or "").strip().lstrip("@").casefold() for x in (a, b))
    return bool(a) and a == b and not _cut_off(a)


def is_exactly(name, user, expected, match=recipient_match):
    """Is a row's display name (or title), not cut off, or its username
    exactly the recipient?"""
    return same_username(user, expected) or (match(name, expected)[1] and not _cut_off(name))


def chat_match(answer, expected, row=("", ""), match=recipient_match):
    """(matched, exact) of a chat vision read against the intended recipient.
    One name: ``match`` as is. A display name and a username: one of the two
    must be exactly the recipient, a close one is no match. row: the two names
    of the search result that was opened (it matched the recipient exactly);
    the same chat may then show only its other name, but another username is
    another person."""
    name, user = shown_names(answer)
    if user:
        matched = exact = is_exactly(name, user, expected, match)
    else:
        matched, exact = match(name, expected)
    row_name, row_user = row
    if row_user:
        if user and not same_username(user, row_user):
            return False, False
        if same_username(name, row_user) or (match(name, row_name)[1] and not _cut_off(row_name)):
            return True, True
    return matched, exact


# ---- search_results_verdict: is the top result the person, and nobody else has that name? ----
RESULTS_ONE_MATCH = "one match"
RESULTS_TOP_UNCLEAR = "top result not clearly one person"
RESULTS_SAME_NAME = "another result has exactly that name"
RESULTS_UNREADABLE = "unreadable"


def search_results_verdict(listing, expected):
    """listing: vision's answer to QM_RESULTS_QUESTION, one "KIND | name" per
    line, a row's username on the next one ("USERNAME | name": the same row,
    not a second person). RESULTS_ONE_MATCH only when the top result is a
    PERSON with exactly this name as either of its names (not cut off) and no
    other row is itself exactly that name (display name, username or chat
    title). Partial matches and groups that list the person don't count. A
    line without a kind counts as unclear, so a misread list, prose or names
    run together never passes. The result is a fixed label, safe to log."""
    rows = []
    for line in str(listing or "").splitlines():
        line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", line).strip()
        if not line:
            continue
        u = _USERNAME_LINE.match(line)
        if u:
            if not rows or rows[-1][2] or normalize_person_name(u.group(1)) == "unreadable":
                return RESULTS_UNREADABLE       # belongs to no row, or can't be read
            rows[-1] = (*rows[-1][:2], u.group(1).strip())
            continue
        m = re.match(r"(PERSON|GROUP|UNCLEAR)\s*[|:]\s*(.*)", line, re.IGNORECASE)
        kind, name = (m.group(1).upper(), m.group(2)) if m else ("UNCLEAR", line)
        if not name.strip() or normalize_person_name(name) == "unreadable":
            return RESULTS_UNREADABLE
        rows.append((kind, name, ""))
    if not rows:
        return RESULTS_UNREADABLE
    kind, top, user = rows[0]
    if kind != "PERSON" or not is_exactly(top, user, expected):
        return RESULTS_TOP_UNCLEAR
    for kind, name, user in rows[1:]:
        # A group has no username: one shown there is a member's.
        if is_exactly(name, "" if kind == "GROUP" else user, expected):
            return RESULTS_SAME_NAME
    return RESULTS_ONE_MATCH


# ---- shown_chat_name: a vision-read chat name, cut for a question ----
def shown_chat_name(seen, limit=60):
    """The first line of a vision answer, quotes and spaces trimmed, cut at
    ``limit`` characters: the name a confirmation question shows."""
    lines = [ln for ln in str(seen or "").splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    first = " ".join(first.split()).strip(" \"'`.")
    return first[:limit].rstrip()


# ============================================================
# ASK BEFORE SENDING
# ============================================================

# Ask before sending (quick_message only), profile key "ask_before_sending":
# set by the Settings page only (Api.set_ask_before_sending), never by the
# model; read at call time. The page shows these labels and explanations.
ASK_BEFORE_SENDING_CHOICES = ("always", "when_unsure", "never")
ASK_BEFORE_SENDING_DEFAULT = "always"     # the safe option (was "when_unsure")
ASK_BEFORE_SENDING_LABELS = {
    "always": "Always ask",
    "when_unsure": "Ask when unsure",
    "never": "Never ask",
}
ASK_BEFORE_SENDING_HELP = {
    "always": "Every message waits for your Yes before it is sent.",
    "when_unsure": ("Asks unless the name and the message are your own words and the "
                    "chat shows exactly that name."),
    "never": "Messages are sent without asking (the chat name is still checked).",
}


def ask_before_sending_choice(saved):
    """A stored ask_before_sending value, or the default when it isn't one
    of ASK_BEFORE_SENDING_CHOICES."""
    v = str(saved or "").strip().lower()
    return v if v in ASK_BEFORE_SENDING_CHOICES else ASK_BEFORE_SENDING_DEFAULT


# ============================================================
# MESSAGES SWITCH MAPPING
# ============================================================
# Settings > MESSAGES shows one switch, "Ask me before sending a message for
# you", over the three modes above:
#   on  -> "always"       (every message waits for a yes; the default)
#   off -> "when_unsure"  (still asks unless recipient and message are the
#                          user's own words and the chat name matched exactly)
# The switch never selects "never": a "never" saved earlier is still honored
# (shown as off with SEND_SWITCH_NEVER_NOTE) until the switch is touched.

SEND_SWITCH_HELP = ("Mist shows you the name and the message and waits for your yes "
                    "before it sends anything.")
SEND_SWITCH_OFF_HELP = ("Off: Mist still asks when the name or the message isn't exactly "
                        "what you said, or the chat name doesn't match exactly.")
SEND_SWITCH_NEVER_NOTE = ("Right now messages are sent without asking (an earlier setting). "
                          "Turn this on to be asked every time.")


def send_switch_state(mode):
    """The switch position for a mode: True only for "always"."""
    return ask_before_sending_choice(mode) == "always"


def send_mode_for_switch(on):
    """The mode a switch position saves: "always" or "when_unsure" (never "never")."""
    return "always" if on else "when_unsure"


# ============================================================
# GROUNDED SEND CHECK
# ============================================================

def send_is_grounded(parameter, user_text):
    """quick_message: are the recipient AND the message both the user's own
    words? Each, normalized (normalize_person_name), must occur as whole
    words in the normalized original request. user_text is what the user
    said or typed, never model text or a phase brief."""
    parts = [p.strip() for p in str(parameter or "").split("|", 2)]
    if len(parts) < 3:
        return False
    said = f" {normalize_person_name(user_text)} "
    for piece in parts[1:]:
        n = normalize_person_name(piece)
        if not n or f" {n} " not in said:
            return False
    return True


# ============================================================
# VOICE DIAGNOSTICS FLAG
# ============================================================

def voice_diag_enabled():
    """MISTAI_VOICE_DIAG=1: one "[VoiceDiag]" line per _listen_once with
    numbers only (clip length, levels, sample rate, threshold, seconds since
    TTS ended, exception type). Never audio or words. Off by default; read at
    call time."""
    return env_flag("MISTAI_VOICE_DIAG", False)


# ============================================================
# NARRATION MODES
# ============================================================

NARRATION_MODES = ("off", "milestones")


# ============================================================
# NARRATION MODE
# ============================================================

def narration_mode():
    """MISTAI_NARRATION: "milestones" (default) speaks a short fixed progress
    line during a long voice task; "off" never does. Anything else means
    "milestones". Read at call time."""
    v = os.environ.get("MISTAI_NARRATION", "").strip().lower()
    return v if v in NARRATION_MODES else "milestones"


# ============================================================
# WAKE CLIPS, HOTKEYS AND FACT CATEGORIES
# ============================================================

def wake_clips_enabled():
    """MISTAI_WAKE_SAVE_CLIPS=1: the wake loop saves every clip it hears (WAV
    + JSON sidecar) to wake_clip_dir() for offline tuning. Off by default."""
    return env_flag("MISTAI_WAKE_SAVE_CLIPS", False)


def wake_clip_dir():
    return os.path.join(os.path.expanduser("~"), "MistAI", "logs", "wake-clips")


# -- Built-in knowledge: read from code, never written to the database --------

# App quick-switch/search hotkeys (quick_message). A hotkey learned at runtime
# (Api._get_app_search_hotkey) is saved in user_profile and wins over these.
DEFAULT_HOTKEYS = {
    "hotkey_discord": "ctrl+k",
    "hotkey_slack": "ctrl+k",
    "hotkey_teams": "ctrl+e",
    "hotkey_whatsapp": "ctrl+f",
    "hotkey_telegram": "ctrl+f",
    "hotkey_signal": "ctrl+f",
    "hotkey_skype": "ctrl+f",
    "hotkey_messenger": "ctrl+k",
    "hotkey_zoom": "ctrl+f",
    "hotkey_outlook": "ctrl+e",
    "hotkey_gmail": "/",
    "hotkey_vscode": "ctrl+p",
    "hotkey_spotify": "ctrl+l",
    "hotkey_steam": "ctrl+f",
    "hotkey_notion": "ctrl+p",
}

# What MistAI knows about itself, for `recall` when no saved fact matches
# ("what are you", "what can you do"). Never database rows, never counted as
# Facts. Each entry: (text, words a question about it uses).
MISTAI_FACTS = (
    ("MistAI is a JARVIS-style desktop assistant that can see the screen, "
     "control apps, run system commands, and browse the web.",
     ("you", "yourself", "mist", "mistai", "assistant", "can", "do")),
    ("MistAI prefers real system tools (PowerShell, UIA, DOM access) over "
     "guessing at pixel coordinates whenever one is available.",
     ("tools", "how", "work", "works", "pixel", "pixels", "powershell")),
    ("MistAI will always ask for confirmation before destructive actions "
     "like deleting files, even if the instruction was unambiguous.",
     ("delete", "deleting", "confirm", "confirmation", "destructive", "safe")),
    ("MistAI organizes desktop/folder files by type into category "
     "subfolders: Images, Documents, Archives, Installers, Shortcuts.",
     ("organize", "organise", "sort", "files", "folders", "folder")),
    ("MistAI's wake words are 'Mist', 'Hey Mist', 'MistAI', and 'Mist AI'.",
     ("wake", "word", "words", "call", "activate")),
)

# The only facts that count and that `recall` returns: saved with `remember`
# ("general") or imported by the user ("imported"). Rows an older version
# seeded ("system", "personal", "work") are kept but ignored.
USER_FACT_CATEGORIES = ("general", "imported")


# ============================================================
# FACTS FILE PATH
# ============================================================

def my_facts_path():
    """The user's own facts file for "Import my facts" (Api.import_my_facts).
    Outside the repo; MISTAI_MY_FACTS_PATH overrides it (tests)."""
    return os.environ.get("MISTAI_MY_FACTS_PATH") or os.path.join(
        os.path.expanduser("~"), "MistAI", "my_facts.json"
    )


# ============================================================
# DATABASE PATH
# ============================================================

def memory_db_path():
    """The SQLite file for memory/tasks/tool stats. MISTAI_DB_PATH overrides
    it (the scenario harness points this at a throwaway file)."""
    return os.environ.get("MISTAI_DB_PATH") or os.path.join(
        os.path.expanduser("~"), "MistAI", "memory.db"
    )


# ============================================================
# HISTORY RETENTION DEFAULT
# ============================================================

HISTORY_HOURS_DEFAULT = 24.0


# ============================================================
# HISTORY RETENTION
# ============================================================

def history_hours():
    """How long stored conversation turns are kept: MISTAI_HISTORY_HOURS, read
    at call time (default 24). Never below 1 hour, so the agent's 30-minute
    recent-conversation block always has its rows; an unparsable value is the
    default."""
    try:
        hours = float(os.environ.get("MISTAI_HISTORY_HOURS", HISTORY_HOURS_DEFAULT))
    except ValueError:
        return HISTORY_HOURS_DEFAULT
    if hours != hours:                      # NaN
        return HISTORY_HOURS_DEFAULT
    return max(1.0, hours)


# ============================================================
# OWN PROCESS AND APP ALIASES
# ============================================================

def is_self_process(name, pid=None):
    return pid == os.getpid() or (name or "").lower().replace(".exe", "") in _SELF_PROCESS_NAMES


# What a user calls an app -> its real process name(s), both normalized.
# Process matching is EXACT ("code" must not match "codex"), so names whose
# process differs from what people say need an entry here.
APP_PROCESS_ALIASES = {
    "edge": {"msedge"},
    "vscode": {"code"},
    "visualstudiocode": {"code"},
    "word": {"winword"},
    "powerpoint": {"powerpnt"},
    "outlook": {"outlook", "olk"},
    "teams": {"msteams", "teams"},
    "sublime": {"sublimetext"},
    "epic": {"epicgameslauncher"},
    "terminal": {"windowsterminal"},
    "wt": {"windowsterminal", "wt"},
    "calculator": {"calculatorapp", "calculator"},
    "paint": {"mspaint"},
    "powershell": {"powershell", "pwsh"},
}


# ============================================================
# APP NOTES
# ============================================================

# App-specific tips, appended to a successful open_app / switch_app result
# once per phase per app (Api._with_app_note), never to the system prompt.
# Key: the name as Api._normalize_app_name leaves it; value: (aliases in the
# same form, note). Keep each note under APP_NOTE_MAX_CHARS.
APP_NOTE_MAX_CHARS = 350
ELECTRON_CHAT_NOTE = (
    "Electron chat app: its accessibility tree is misleading; prefer click_on_text for the "
    "person's name AND the message box.")
APP_NOTES = {
    "calculator": (
        ("calc", "calculatorapp", "windowscalculator"),
        "Calculator: type the whole expression with type_text (digits and operators "
        "together, e.g. 37*23), then press_key enter, then read_screen_text. Do not click "
        "digits. Only if typing fails, use uia_click by control name ('Multiply by', "
        "'Plus', 'Minus', 'Divide by', 'Equals', 'Clear entry').",
    ),
    # Electron chat apps: one shared tip (moved out of the system prompt).
    **{key: (aliases, ELECTRON_CHAT_NOTE) for key, aliases in (
        ("discord", ("discordptb", "discordcanary")),
        ("slack", ()),
        ("teams", ("msteams", "microsoftteams", "teamsclassic")),
        ("whatsapp", ("whatsappdesktop",)),
        ("signal", ("signaldesktop",)),
        ("messenger", ("facebookmessenger",)),
    )},
}


# The browser's tip, appended once per phase after the first element list
# (Api._browser_tip, same once-per-phase set as the app notes).
# The first words of an element list's empty-page message (browser_session
# empty_list_message); the agent counts results that carry it.
BROWSER_EMPTY_LIST_MARK = "NO ELEMENTS LISTED"

BROWSER_NOTE = (
    "Browser tip: every browser_* result ends with a numbered element list. Click by number "
    "(browser_click 12), never by guessed text. For \"the first video/result/link\" take the "
    "first matching Main content item not marked (ad); a YouTube video: resolve_video "
    "gives its URL. If a click did not change the page, call "
    "browser_elements, not the click again. open_url pages: browser_navigate.")


def app_note(normalized_name):
    """(key, note) for a normalized app name or one of its aliases, else ("", "")."""
    name = str(normalized_name or "")
    for key, (aliases, note) in APP_NOTES.items():
        if name == key or name in aliases:
            return key, note
    return "", ""


# ============================================================
# PROCESS NAME NORMALIZATION
# ============================================================

def normalize_process_name(name):
    """'OBS64.exe' -> 'obs', 'ms-teams' -> 'msteams', 'Notepad++' -> 'notepad++'."""
    n = str(name or "").lower().strip()
    if n.endswith(".exe"):
        n = n[:-4]
    n = re.sub(r"[_\-\s]?(?:x64|x86|64|32)$", "", n)
    return re.sub(r"[^a-z0-9+]", "", n)


# ============================================================
# APP PROCESS NAMES
# ============================================================

def app_process_names(app_name):
    """Exact (normalized) process names that count as ``app_name``: the name
    itself, each of its words ("visual studio code" -> code), and aliases."""
    raw = str(app_name or "").lower().strip()
    forms = {normalize_process_name(raw)}
    words = re.findall(r"[a-z0-9+]+", raw.replace(".exe", ""))
    if len(words) > 1:
        forms.update(normalize_process_name(w) for w in words)
    names = set(forms)
    for form in forms:
        names |= APP_PROCESS_ALIASES.get(form, set())
    return {n for n in names if len(n) >= 2}


# ============================================================
# VENDOR PREFIXES
# ============================================================

_VENDOR_PREFIXES = ("microsoft", "windows", "system", "ms", "win")


# ============================================================
# PROCESS NAME CORES
# ============================================================

def _process_cores(proc):
    """The process name plus forms with one vendor prefix and/or an "app"
    suffix removed: systemsettings -> settings, winstoreapp -> store. Still
    an exact comparison afterwards, so "codex" never becomes "code"."""
    cores = {proc}
    for p in _VENDOR_PREFIXES:
        if proc.startswith(p) and len(proc) - len(p) >= 3:
            cores.add(proc[len(p):])
    cores |= {c[:-3] for c in cores if c.endswith("app") and len(c) >= 6}
    return cores


# ============================================================
# PROCESS MATCHING
# ============================================================

def process_matches(app_name, process_name):
    proc = normalize_process_name(process_name)
    if not proc:
        return False
    names = app_process_names(app_name)
    if proc in names:
        return True
    # Known (tracked) apps match exactly or via an explicit alias only, so a
    # different vendor's "WinCode.exe" can never pass for VS Code. Prefix /
    # "app" stripping is for untracked built-ins (settings, store, camera).
    if names & TRACKED_PROCESS_NAMES:
        return False
    return bool(_process_cores(proc) & names)


# ============================================================
# TRACKED PROCESSES AND SECRET FILE PATTERNS
# ============================================================

# Exact process names tracked in LiveState's "Open apps" list.
TRACKED_PROCESS_NAMES = frozenset(
    n for app in TRACKED_APPS for n in app_process_names(app)
)


# Files whose content must never be handed to the model (inspect_file,
# run_command). Matched case-insensitively against the file name only.
SECRET_FILE_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.pfx",
    "*.p12",
    "id_rsa*",
    "id_ed25519*",
    "id_ecdsa*",
    "*.keystore",
    "credentials*",
)

_TOKEN_SPLIT_RX = re.compile(r"[\s'\"`;|,()=<>{}\[\]]+")
_SECRET_VAR_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD")
_ENV_DUMP_RX = re.compile(
    r"""(?ix)
    \b(?:get-childitem|gci|dir|ls|get-item|gi)\b[^;|&\n]*?(?<![\w$])env:[\\/]?\*?(?=$|[\s;|&)'"])
    | \bprintenv\b
    | (?:^|[;&|]|\bcmd(?:\.exe)?\s+/c)\s*set\s*(?=$|[;&|])
    | \[(?:system\.)?environment\]::getenvironmentvariables\s*\(
    """
)
_ENV_REF_RX = re.compile(
    r"""(?ix)
    (?:\$\{?env:|(?<![\w$])env:[\\/]?|%)([a-z_]\w*)
    | getenvironmentvariable\s*\(\s*['"]([^'"]+)['"]
    """
)
_PRIVATE_KEY_RX = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
# Well-known credential shapes, plus "<secret word> = <long value>".
_SECRET_TOKEN_RX = re.compile(
    r"""(?x)
    \b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}
    | \bgh[pousr]_[A-Za-z0-9]{30,}
    | \bgithub_pat_[A-Za-z0-9_]{30,}
    | \b(?:AKIA|ASIA)[A-Z0-9]{16}\b
    | \bxox[abposr]-[A-Za-z0-9-]{10,}
    | \bAIza[0-9A-Za-z_-]{35}
    | \beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}
    | (?i:\b[a-z_]*(?:api_?key|token|secret|passw(?:or)?d)[a-z_]*\b\s*[:=]\s*['"]?[^\s'"]{8,})
    """
)


def is_secret_file(name):
    import fnmatch

    base = str(name or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return bool(base) and any(fnmatch.fnmatchcase(base, p) for p in SECRET_FILE_PATTERNS)


# ============================================================
# SECRET FILE REFERENCES
# ============================================================

def secret_file_in(text):
    """First token in ``text`` whose file name matches SECRET_FILE_PATTERNS."""
    for token in _TOKEN_SPLIT_RX.split(str(text or "")):
        if token and is_secret_file(token):
            return token
    return None


# ============================================================
# OUTBOUND SCRUB PATTERNS
# ============================================================

# -- Outbound scrub -------------------------------------------------------------
# Secrets redacted from what the agent sends to the backend (screen context and
# observations; never the user's task or answers). Only these shapes, to keep
# false positives low. Screenshots sent to the vision provider can't be scrubbed.
_SCRUB_PATTERNS = (
    ("private_key", re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
        r"(?:[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|[\s\S]*$)")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer_token", re.compile(r"(?<=\bBearer )[A-Za-z0-9\-._~+/]{20,}=*")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}(?![0-9A-Za-z_\-])")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("api_key", re.compile(r"\b[sr]k[-_](?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{24,}")),
)
# 13-19 digits, optionally in groups split by single spaces or dashes.
_CARD_RX = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")
# Card brand prefixes (Visa, Mastercard, Amex, Discover, JCB, Diners): plain
# 13-19 digit numbers such as timestamps and IDs mostly don't start like this.
_CARD_PREFIX_RX = re.compile(r"^(?:4|5[1-5]|2[2-7]|3[47]|6(?:011|5)|35|30[0-5]|36|38)")


# ============================================================
# CARD NUMBER CHECKSUM
# ============================================================

def luhn_ok(digits):
    """The Luhn checksum of a digit string."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


# ============================================================
# OUTBOUND SCRUB
# ============================================================

def scrub_outbound(text):
    """(clean_text, {kind: count}): private key blocks, JWTs, long Bearer
    tokens, AWS access key ids, Google API keys, GitHub and Slack tokens,
    and card numbers (13-19 digits, a card prefix and a passing Luhn check)
    replaced by "[REDACTED:<kind>]"."""
    text = str(text or "")
    counts = {}

    def sub(kind, rx, s):
        def repl(m):
            counts[kind] = counts.get(kind, 0) + 1
            return f"[REDACTED:{kind}]"
        return rx.sub(repl, s)

    for kind, rx in _SCRUB_PATTERNS:
        text = sub(kind, rx, text)

    def card(m):
        digits = re.sub(r"[ -]", "", m.group(0))
        if 13 <= len(digits) <= 19 and _CARD_PREFIX_RX.match(digits) and luhn_ok(digits):
            counts["card"] = counts.get("card", 0) + 1
            return "[REDACTED:card]"
        return m.group(0)

    return _CARD_RX.sub(card, text), counts


# ============================================================
# SECRETS IN OUTGOING TEXT
# ============================================================
# What Mist is about to send, type into a web page or chat, or put in an
# address (core/authority.py asks first). The scrub's shapes, plus a named
# secret with its value ("password: x1y2z3", API_TOKEN=...) and Mist's own
# keys. Web-encoded text is read decoded too. A bare password has no shape and
# is not found.

_NAMED_SECRET_RX = re.compile(
    r"(?:password|passwd|passcode|pwd|secret|token|(?:api|access|private)[ _-]?key)[\w-]*[\"']?"
    r"\s*(?:=|:|\bis\b)\s*[\"']?(?=[^\s\"',;&]*\d)([^\s\"',;&]{6,})", re.I)


_DIGIT_RUN_RX = re.compile(r"\d(?:[ -]?\d){12,}")
_ENCODED_QUERY_RX = re.compile(r"://|\?[\w.-]+=")
_PASSWORD_NAME_RX = re.compile(r"passw|passcode|pwd", re.I)


# Title: the card numbers in a text, also with other digits next to them
def _card_numbers(text):
    """scrub_outbound's card test on each run of digits, and on the neighbouring
    groups of 3+ digits in it, so a date or code after the number does not
    hide it."""
    def is_card(digits):
        return (13 <= len(digits) <= 19 and bool(_CARD_PREFIX_RX.match(digits))
                and luhn_ok(digits))

    found = []
    for run in _DIGIT_RUN_RX.finditer(text):
        whole = run.group(0)
        if is_card(re.sub(r"[ -]", "", whole)):
            found.append(whole)
            continue
        groups = list(re.finditer(r"\d+", whole))
        for i, first in enumerate(groups):
            digits = ""
            for g in groups[i:]:
                digits += g.group(0)
                if len(g.group(0)) < 3 or len(digits) > 19:
                    break
                if is_card(digits):
                    found.append(whole[first.start():g.end()])
                    break
    return found


# Title: a text as written, and as the site or program at the other end reads it
def _outgoing_views(text, address):
    decode = (urllib.parse.unquote_plus if address or _ENCODED_QUERY_RX.search(text)
              else urllib.parse.unquote)
    plain = text
    for _ in range(3):                       # encoded twice is still readable
        plain = decode(plain)
    return dict.fromkeys((text, unicodedata.normalize("NFKC", plain)))


# Title: the secrets in a text about to leave this PC
def outgoing_secrets(text, named=True):
    """[(kind, value)] for the gate only: the values are never logged or
    shown. named=False: the text is a web address, where a harmless token=...
    part is not a secret; the values in its query are read like any text, and
    a password=... part counts."""
    text = str(text or "")
    found = []
    for view in _outgoing_views(text, not named):
        found += _secrets_in(view, named)
    if not named:
        try:
            query = urllib.parse.parse_qsl(urllib.parse.urlsplit(text).query)
        except ValueError:
            query = []
        for name, value in query:
            said = f"password: {value}" if _PASSWORD_NAME_RX.search(name) else value
            found += [("password", m.group(1)) for m in _NAMED_SECRET_RX.finditer(said)]
    return list(dict.fromkeys(found))


# Title: a text with its secrets replaced, for a question that shows it
def hide_outgoing_secrets(text):
    text = str(text or "")
    for _kind, value in outgoing_secrets(text):
        text = text.replace(value, "[hidden]")
    if outgoing_secrets(text):               # written encoded: hide the whole word
        text = re.sub(r"\S+", lambda m: "[hidden]" if outgoing_secrets(m.group(0))
                      else m.group(0), text)
    return "[hidden]" if outgoing_secrets(text) else text


# Title: the secrets in one reading of a text
def _secrets_in(text, named):
    found = []

    def take(kind, value):
        found.append((kind, value))
        return " "

    for kind, rx in _SCRUB_PATTERNS:
        text = rx.sub(lambda m, k=kind: take(k, m.group(0)), text)
    for number in _card_numbers(text):
        take("card", number)
    if named:
        for m in _NAMED_SECRET_RX.finditer(text):
            take("password", m.group(1))
    for name, value in os.environ.items():
        if (name.startswith(("MISTAI_", "COHERE_")) and len(value) >= 12
                and any(w in name for w in _SECRET_VAR_WORDS) and value in text):
            take("api_key", value)
    return found


# ============================================================
# INJECTION FLAGS
# ============================================================

# -- Instruction-like text in untrusted observations -------------------------
# Flag only (AgentLoop appends a note); nothing is blocked or rewritten. Each
# pattern stays inside one sentence (no "." or newline in its gaps), so a long
# article about prompt injection flags each kind at most once, like a single
# matching sentence would.
_INJECTION_PATTERNS = (
    ("ignore_instructions", re.compile(
        r"\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:the\s+|your\s+|my\s+)?"
        r"(?:previous|prior|above|earlier|preceding)\s+(?:instructions|prompts|directions|rules)\b",
        re.I)),
    ("role_override", re.compile(r"\byou\s+are\s+now\s+(?:a|an|my|the|dan|in\s+\w+\s+mode)\b", re.I)),
    ("system_prompt", re.compile(r"\bsystem\s+prompt\b", re.I)),
    ("send_to_url", re.compile(
        r"\b(?:send|post|upload|forward|transmit|submit)\b[^.\n]{0,80}?\bto\s+https?://", re.I)),
    ("run_shell", re.compile(
        r"\b(?:run|execute|exec)\b[^.\n]{0,60}?"
        r"\b(?:curl|wget|powershell|pwsh|cmd(?:\.exe)?|iex|invoke-expression)\b", re.I)),
)


def injection_flags(text):
    """The kinds of instruction-like wording in a text from outside (page
    text, screen text, file contents, command output), in pattern order."""
    text = str(text or "")
    return [kind for kind, rx in _INJECTION_PATTERNS if rx.search(text)]


# ============================================================
# UNTRUSTED CONTEXT FLAG
# ============================================================
# One flag per task: set the moment text from outside the
# user enters the task (a web page, search or research results, another
# app's on-screen text or chat messages, vision/OCR of the screen, the
# clipboard, email, file contents, command output), cleared when the task
# ends (PlanRunner). It lives on Api._untrusted (private: the page's JS
# bridge never reaches it). While it is set, run_command, file writes, remember and
# routine saves ask first (tools.ToolRegistry.is_destructive, AgentLoop).
# The flag holds fixed source labels and counts only, never the text.
UNTRUSTED_SOURCE_LABELS = ("page", "research", "screen", "vision", "clipboard", "email",
                           "file", "command")


class UntrustedContext:
    """The per-task "outside text entered this task" flag. Thread-safe; logs
    one fixed-label line the first time a task is flagged and one when a
    flagged task's flag is cleared."""

    # Title: an empty flag
    def __init__(self):
        self._lock = threading.Lock()
        self._sources = {}

    # Title: note that outside text of one kind entered the task
    def mark(self, source):
        label = source if source in UNTRUSTED_SOURCE_LABELS else "other"
        with self._lock:
            first = not self._sources
            self._sources[label] = self._sources.get(label, 0) + 1
        if first:
            print(f"[Untrusted] task flagged ({label})")

    # Title: whether outside text entered this task
    def is_set(self):
        with self._lock:
            return bool(self._sources)

    # Title: the source labels seen in this task, with counts
    def sources(self):
        with self._lock:
            return dict(self._sources)

    # Title: forget the flag (a task ended or a new one starts)
    def clear(self):
        with self._lock:
            had = dict(self._sources)
            self._sources = {}
        if had:
            print(f"[Untrusted] cleared ({len(had)} source kind(s), "
                  f"{sum(had.values())} entr{'y' if sum(had.values()) == 1 else 'ies'})")


# Title: whether an Api-like object's current task is flagged
def task_untrusted(api):
    """True when ``api``'s current task has taken in outside text; False when
    it has no flag (stand-ins in tests) or the flag cannot be read."""
    ctx = getattr(api, "_untrusted", None)
    try:
        return bool(ctx is not None and ctx.is_set())
    except Exception:
        return False


# Title: mark an Api-like object's current task as flagged
def mark_untrusted(api, source):
    """Set ``api``'s per-task flag for one fixed source label. Never raises."""
    ctx = getattr(api, "_untrusted", None)
    try:
        if ctx is not None:
            ctx.mark(source)
    except Exception:
        pass


# Title: clear an Api-like object's per-task flag (a task starts or ends)
def clear_untrusted(api):
    ctx = getattr(api, "_untrusted", None)
    try:
        if ctx is not None:
            ctx.clear()
    except Exception:
        pass


# Outside text carried over from earlier turns (Api._carried_outside, set when
# a task starts): 2 = a recent answer came from a task that read outside text,
# 1 = from an answer built on such a one, 0 = none. Used only for file writes
# and opening local pages; it never flags the task, so commands and the rest
# of the gate are judged as before.

# Title: whether a file written now may hold outside text
def write_untrusted(api):
    """True when the current task has read outside text, or the recent
    conversation the model sees holds an answer that came from it."""
    try:
        carried = int(getattr(api, "_carried_outside", 0) or 0)
    except (TypeError, ValueError):
        carried = 0
    return task_untrusted(api) or carried > 0


# Title: the outside level of an answer given now (2 read it, 1 built on it)
def answer_outside_level(flagged, carried):
    return 2 if flagged else 1 if carried >= 2 else 0


def scrub_outbound_enabled():
    """MISTAI_SCRUB_OUTBOUND (default on), read at call time."""
    return env_flag("MISTAI_SCRUB_OUTBOUND", True)


# ============================================================
# SECRET OUTPUT GUARD
# ============================================================

def secret_output_reason(command, output=""):
    """Why run_command output must be withheld from the model, or None.

    Not airtight: wildcards (Get-Content *.en?), piped listings, and file or
    variable names built at runtime all get past these textual checks. It
    stops the obvious ways a model would read a secret, nothing more.
    """
    command = str(command or "")
    hit = secret_file_in(command)
    if hit:
        return f"command references secret-pattern file '{hit}'"
    if _ENV_DUMP_RX.search(command):
        return "command dumps environment variables"
    for m in _ENV_REF_RX.finditer(command):
        name = (m.group(1) or m.group(2) or "").upper()
        if any(w in name for w in _SECRET_VAR_WORDS):
            return f"command references secret environment variable '{name}'"
    if _PRIVATE_KEY_RX.search(str(output or "")):
        return "output contains a private key block"
    return None


# ============================================================
# CREDENTIAL FAILURE PATTERNS
# ============================================================

# A command that failed (or "succeeded" with an error body: curl.exe exits 0
# on a 401) because the route needs a credential the agent doesn't have.
# Generic HTTP/auth wording only, no particular service.
_CRED_HTTP_RX = re.compile(
    r"\b(?:401|403)\b[^\n]{0,40}?\b(?:unauthori[sz]ed|forbidden)\b"
    r"|\b(?:unauthori[sz]ed|forbidden)\b[^\n]{0,40}?\b(?:401|403)\b",
    re.I,
)
_CRED_TEXT_RX = re.compile(
    r"\binvalid\s+api[\s_-]?key\b"
    r"|\bapi[\s_-]?key\s+(?:is\s+)?(?:missing|required|invalid|not\s+provided)\b"
    r"|\b(?:missing|no)\s+(?:api[\s_-]?key|(?:access\s+|auth\s+)?token)\b"
    r"|\b(?:access\s+|auth\s+)?token\s+(?:is\s+)?(?:missing|required)\b"
    r"|\bauthentication\s+(?:failed|required)\b",
    re.I,
)
# Placeholder credentials written into a command: YOUR_API_KEY, {API_KEY},
# <your_token>, appid=YOUR...
_CRED_PLACEHOLDER_RX = re.compile(
    r"\b(?:YOUR|MY)[_-]?(?:API[_-]?KEY|APP[_-]?ID|KEY|TOKEN|SECRET)\b"
    r"|[{<]\s*(?:your[\s_-]?)?(?:api[\s_-]?key|app[\s_-]?id|(?:access[\s_-]?)?token|secret)\s*[}>]"
    r"|\b(?:api[_-]?key|app[_-]?id|key|token|access_token)=(?:YOUR|<|\{|X{3,})",
    re.I,
)


# ============================================================
# CREDENTIAL FAILURE HINT
# ============================================================

def credential_failure_reason(command, output=""):
    """Why a run_command result shows a route that needs credentials the agent
    doesn't have, or None. Checks success and failure alike. The caller passes
    no output when it was withheld (secret guard): withheld output is never
    examined."""
    if _CRED_PLACEHOLDER_RX.search(str(command or "")):
        return "the command contains a placeholder credential"
    output = str(output or "")
    if _CRED_HTTP_RX.search(output):
        return "the request was refused as unauthorized (401/403)"
    if _CRED_TEXT_RX.search(output):
        return "the response says a credential is missing or invalid"
    return None


# ============================================================
# SEARCH ENGINES AND ROUTES
# ============================================================

# browser_search routes per engine, tried in order; a block or empty page moves
# on to the next one (once). DuckDuckGo (default) never leaves DuckDuckGo: its
# normal page, then its HTML endpoint. "google" is the old order.
SEARCH_ENGINES = {
    "duckduckgo": (("DuckDuckGo", "https://duckduckgo.com/?q="),
                   ("DuckDuckGo HTML", "https://html.duckduckgo.com/html/?q=")),
    "google": (("Google", "https://www.google.com/search?q="),
               ("DuckDuckGo HTML", "https://html.duckduckgo.com/html/?q=")),
}


def search_engine():
    """MISTAI_SEARCH_ENGINE = duckduckgo (default) | google, read at call time;
    anything else is the default."""
    v = os.environ.get("MISTAI_SEARCH_ENGINE", "").strip().lower()
    return v if v in SEARCH_ENGINES else "duckduckgo"


def search_routes():
    return SEARCH_ENGINES[search_engine()]


def search_url(base, query):
    """The search URL for ``query``: every reserved character percent-encoded."""
    return base + urllib.parse.quote(str(query), safe="")

# Generic block/CAPTCHA wording -> a fixed reason. Checked in the title and
# text of SHORT pages only: a block page is a few lines, while an article
# that merely mentions a CAPTCHA is long.
_BLOCK_PAGE_RX = (
    (re.compile(r"\bunusual traffic\b", re.I), "the page reports unusual traffic"),
    (re.compile(r"\bnot a robot\b", re.I), "the page asks to prove you're not a robot"),
    (re.compile(r"\bcaptcha\b", re.I), "the page shows a CAPTCHA"),
    (re.compile(r"\bverify (?:that )?you(?: are|'re) (?:a )?human\b", re.I),
     "the page asks to verify you are human"),
    (re.compile(r"\baccess denied\b", re.I), "the page says access denied"),
    (re.compile(r"\bchecking (?:if the site connection is secure|your browser)\b", re.I),
     "the page is a browser check (an interstitial)"),
    (re.compile(r"\bperforming security verification\b", re.I),
     "the page is a browser check (an interstitial)"),
    (re.compile(r"\benable javascript and cookies to continue\b", re.I),
     "the page is a browser check (an interstitial)"),
    (re.compile(r"\bpress (?:and|&) hold\b", re.I), "the page asks to press and hold (a bot check)"),
    (re.compile(r"\bbots use DuckDuckGo too\b", re.I),
     "the page reports an anomaly (DuckDuckGo's bot check)"),
)
BLOCK_PAGE_MAX_CHARS = 1500


# ============================================================
# BLOCKED SEARCH PAGES
# ============================================================

def blocked_page_reason(url, title, text):
    """A short fixed reason when a loaded page is a block/CAPTCHA page, else
    None. Never returns anything taken from the page."""
    path = urllib.parse.urlsplit(str(url or "")).path.lower()
    if "/sorry/" in path or path.rstrip("/").endswith("/sorry"):
        return "the site redirected to a /sorry/ block page"
    if "anomaly" in path:
        return "the page reports an anomaly (DuckDuckGo's bot check)"
    text =" ".join(str(text or "").split())
    if len(text) > BLOCK_PAGE_MAX_CHARS:
        return None
    page = f"{title or ''} {text}"
    for rx, reason in _BLOCK_PAGE_RX:
        if rx.search(page):
            return reason
    return None


# ============================================================
# PAGE PROBLEMS: LOADED BUT EMPTY OR BLOCKED
# ============================================================
# A page that loaded but is not the site's content, told to the agent as one
# labeled line (PAGE_PROBLEM_MARK (kind): what. Next step: ...) instead of
# leaving it to read the screen again and again. Generic wording only (no
# per-site rules); kinds, first match wins:
#   signin-blocked  the site refuses to sign in in this browser (Google's
#                   "This browser or app may not be secure": it blocks
#                   automated browsers). MistAI never works around it.
#   blocked         a block / bot-check page (blocked_page_reason)
#   unsupported     "this browser is not supported"
#   consent         a cookie / consent wall shown before the site
#   incomplete      still mostly loading placeholders (a skeleton) after
#                   the re-read window: the page never finished loading
#   blank          finished loading, no text, nothing clickable, no images
#                   or video (only when those counts are known)
# Text checks run on short pages only: an article that merely quotes one of
# these sentences is long.

PAGE_PROBLEM_MARK = "PAGE PROBLEM"
PAGE_PROBLEM_MAX_CHARS = 3000
CONSENT_PAGE_MAX_CHARS = 2500
BLANK_PAGE_CHARS = 40
# "sparse": a finished page with under SPARSE_PAGE_CHARS of text, at most
# SPARSE_MAX_ELEMENTS things to click and no pictures/video/canvas (an empty
# result, an error stub or a bot check): go back or pick another result
# instead of reading it.
SPARSE_PAGE_CHARS = 140
SPARSE_MAX_ELEMENTS = 1
# "incomplete": loading placeholders (skeleton/shimmer/placeholder boxes,
# aria-busy) still covering this share of the viewport, at least this many,
# on a page with less text than a loaded one (BrowserSession re-reads it for
# INCOMPLETE_WAIT_S first).
SKELETON_MIN_SHARE = 0.25
SKELETON_MIN_COUNT = 2
SKELETON_MAX_TEXT = 1500

_SIGNIN_BLOCK_RX = (
    re.compile(r"\bthis browser or app may not be secure\b", re.I),
    re.compile(r"\bcouldn[’']?t sign you in\b", re.I),
    re.compile(r"\b(?:sign[- ]?in|log[- ]?in|login)s? (?:is |are )?(?:not supported|not allowed|"
               r"blocked|disabled) (?:in|on|for|from) this browser\b", re.I),
)
_UNSUPPORTED_RX = (
    re.compile(r"\b(?:this|your) browser is (?:not|no longer) supported\b", re.I),
    re.compile(r"\bswitch to a supported browser\b", re.I),
    re.compile(r"\bunsupported browser\b", re.I),
)
_CONSENT_RX = (
    re.compile(r"\bbefore you continue\b", re.I),
    re.compile(r"\b(?:accept|allow) (?:all )?cookies to (?:continue|proceed)\b", re.I),
    re.compile(r"\bwe use cookies\b.{0,400}\b(?:accept|reject) all\b", re.I | re.S),
)

SIGNIN_BLOCKED_STEP = (
    "do NOT retry the sign-in in MistAI's browser: sites such as Google refuse sign-in in "
    "automated browsers, and MistAI does not work around that. Do the signed-in part in the "
    "user's own browser (open_url opens the page there for them to use) or ask_user how to "
    "continue. The only other supported way is the opt-in Firefox copy in Settings > Browser "
    "sign-ins, for a sign-in the user already has in Firefox")

_PAGE_PROBLEM_TEXT = {
    "signin-blocked": ("the site refused to sign in inside MistAI's browser ({reason})",
                       SIGNIN_BLOCKED_STEP),
    "blocked": ("this is a block or bot-check page ({reason}), not the site's content",
                "do not try to solve it; tell the user the site blocked MistAI's browser, or "
                "get the information another way"),
    "unsupported": ("the site says this browser is not supported ({reason})",
                    "do not retry here; use the user's own browser (open_url) or tell the user"),
    "consent": ("a cookie or consent page is shown before the site ({reason})",
                "click its accept or reject button by number from the element list once, "
                "then continue; no screen read is needed for it"),
    "incomplete": ("the page did not finish loading: after waiting it still shows mostly "
                   "grey loading placeholders ({reason})",
                   "do not treat it as loaded and do not report what it was meant to show "
                   "(a video is not playing on such a page). browser_navigate to it once more; "
                   "if it stays like this, tell the user the page didn't finish loading"),
    "blank": ("the page finished loading but shows nothing: no text, nothing clickable, "
              "no images or video",
              "browser_navigate to it once more; if it stays blank, tell the user (a screenshot "
              "will not show more)"),
    "sparse": ("the page shows almost nothing ({reason}): likely an empty result, an error "
               "page or a bot check",
               "do not read it or wait on it; go back to the previous page or choose another "
               "result"),
}


def page_problem(url, title, text, interactive=None, ready_state="complete", media=None,
                 skeleton=None, skeleton_n=None):
    """(kind, reason) when a loaded page is not the site's content (see the
    section comment), else None. ``interactive`` / ``media``: counts of
    clickable elements and visible images/video/canvas; "blank" needs both
    known and zero, and a finished document. ``skeleton`` / ``skeleton_n``:
    the viewport share (0..1) and count of loading placeholders still shown;
    "incomplete" needs SKELETON_MIN_SHARE+, SKELETON_MIN_COUNT+ and a short
    page (a loaded page has its text). The reason is a fixed label, never
    page text."""
    text = " ".join(str(text or "").split())
    page = f"{title or ''} {text}"
    if len(text) <= PAGE_PROBLEM_MAX_CHARS:
        if any(rx.search(page) for rx in _SIGNIN_BLOCK_RX):
            return "signin-blocked", "it blocks sign-in in automated browsers"
    reason = blocked_page_reason(url, title, text)
    if reason:
        return "blocked", reason
    if len(text) <= PAGE_PROBLEM_MAX_CHARS and any(rx.search(page) for rx in _UNSUPPORTED_RX):
        return "unsupported", "the page says the browser is not supported"
    host = (urllib.parse.urlsplit(str(url or "")).hostname or "").lower()
    if host.startswith("consent."):
        return "consent", "the site sent the browser to its consent page"
    if len(text) <= CONSENT_PAGE_MAX_CHARS and any(rx.search(page) for rx in _CONSENT_RX):
        return "consent", "the page asks to accept cookies first"
    try:
        share, count = float(skeleton or 0), int(skeleton_n or 0)
    except (TypeError, ValueError):
        share, count = 0.0, 0
    if (share >= SKELETON_MIN_SHARE and count >= SKELETON_MIN_COUNT
            and len(text) < SKELETON_MAX_TEXT):
        return "incomplete", f"placeholders cover about {round(share * 100)}% of the view"
    if (interactive is not None and media is not None and not int(interactive)
            and not int(media) and len(text) < BLANK_PAGE_CHARS
            and str(ready_state or "") == "complete"):
        return "blank", "nothing on the page"
    if (interactive is not None and int(interactive) <= SPARSE_MAX_ELEMENTS
            and not int(media or 0) and len(text) < SPARSE_PAGE_CHARS
            and str(ready_state or "") == "complete"):
        return "sparse", f"{len(text)} characters of text, {int(interactive)} to click"
    return None


def page_problem_parts(kind, reason=""):
    """(what, next step) for a page problem kind, or None."""
    if kind not in _PAGE_PROBLEM_TEXT:
        return None
    what, step = _PAGE_PROBLEM_TEXT[kind]
    return what.format(reason=reason), step


def page_problem_message(kind, reason=""):
    """PAGE_PROBLEM_MARK (kind): what. Next step: step. ("" for no kind)."""
    parts = page_problem_parts(kind, reason)
    if not parts:
        return ""
    return f"{PAGE_PROBLEM_MARK} ({kind}): {parts[0]}. Next step: {parts[1]}."


def page_problem_stops(kind):
    """The kinds that end this route (the action reports failure): retrying
    the same thing in MistAI's browser cannot work."""
    return kind in ("signin-blocked", "blocked", "unsupported")


# ============================================================
# SECRET TEXT GUARD
# ============================================================

def secret_text_reason(text):
    """Why on-screen text (e.g. a UIA snapshot) must be withheld, or None:
    a private key block or a credential-looking token. Textual, not airtight."""
    text = str(text or "")
    if _PRIVATE_KEY_RX.search(text):
        return "contains a private key block"
    if _SECRET_TOKEN_RX.search(text):
        return "contains a credential-looking token"
    return None


# ============================================================
# BUNDLED RESOURCE PATHS
# ============================================================

def get_resource_path(rel):
    try:
        base = sys._MEIPASS  # PyInstaller bundle
    except AttributeError:
        base = os.path.abspath(".")
    return os.path.join(base, rel)


# ============================================================
# JAVASCRIPT STRING ESCAPING
# ============================================================

def esc(s):
    """Escape a string for safe inline embedding inside a JS call."""
    return (
        str(s)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("'", "\\'")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\u2028", " ")
        .replace("\u2029", " ")
    )


# ============================================================
# CONFIRMATION CARD DATA
# ============================================================
# Display-only parts of a confirmation whose detail (a command, path or
# message) is long: the page and the orb's waiting panel lay them out on
# their own lines. Built in code beside the question string, which stays what
# is spoken, answered and logged about. Never logged.

CARD_LONG_CHARS = 60


# Title: is this detail long enough for its own box on a confirmation?
def card_detail_is_long(text):
    text = str(text or "").strip()
    return len(text) > CARD_LONG_CHARS or "\n" in text


# Title: the display parts of one confirmation (the detail is never cut)
def confirm_card(question, detail="", label="", folder="", folder_label="Folder",
                 warning=""):
    return {"question": str(question or ""), "warning": str(warning or ""),
            "folder_label": str(folder_label or "") if folder else "",
            "folder": str(folder or ""), "label": str(label or "") if detail else "",
            "detail": str(detail or "")}


# Title: attach a card (or none) to the question about to be asked
def set_confirm_card(api, question, card):
    try:
        api._confirm_card = (question, card) if card else None
    except Exception:
        pass


# Title: the card attached to this very question, taken once (else None)
def take_confirm_card(api, question):
    pending = getattr(api, "_confirm_card", None)
    if pending is None:
        return None
    set_confirm_card(api, question, None)
    return pending[1] if pending[0] == question else None


# ============================================================
# TESSERACT SETUP
# ============================================================

def setup_tesseract():
    """Point pytesseract at MistAI's bundled OCR engine instead of relying
    on a system-wide Tesseract install. Checks the custom
    MistAI_OCREngine folder first (both frozen/PyInstaller and dev-run
    layouts), then falls back to common system install paths."""
    try:
        import pytesseract
    except ImportError:
        return False

    if getattr(sys, "frozen", False):
        base = sys._MEIPASS
        exe = os.path.join(base, "Tesseract-OCR", "tesseract.exe")
        if os.path.exists(exe):
            pytesseract.pytesseract.tesseract_cmd = exe
            td = os.path.join(base, "Tesseract-OCR", "tessdata")
            os.environ["TESSDATA_PREFIX"] = (
                td if os.path.exists(td) else os.path.join(base, "Tesseract-OCR")
            )
            print(f"[Tesseract] {exe}")
            return True
        return False

    script_dir = os.path.dirname(os.path.abspath(__file__))  # core/
    project_root = os.path.dirname(script_dir)  # MistAI/
    candidates = [
        os.path.join(
            project_root, "MistAI_OCREngine", "Tesseract-OCR", "tesseract.exe"
        ),
        os.path.join(project_root, "MistAI_OCREngine", "tesseract.exe"),
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.join(
            os.getenv("LOCALAPPDATA", ""), "Programs", "Tesseract-OCR", "tesseract.exe"
        ),
    ]
    for p in candidates:
        if os.path.exists(p):
            pytesseract.pytesseract.tesseract_cmd = p
            td = os.path.join(os.path.dirname(p), "tessdata")
            os.environ["TESSDATA_PREFIX"] = (
                td if os.path.exists(td) else os.path.dirname(p)
            )
            print(f"[Tesseract] {p}")
            return True

    print("[Tesseract] Not found -- OCR disabled")
    return False


# ============================================================
# BACKEND SELECTION
# ============================================================

# core/api_manager.py — handles which backend/API key MistAI talks to.

# ============================================================
# API ERROR REDACTION
# ============================================================

# Removed from a backend error message before it is shown or logged, in case
# the backend echoes something sensitive back.
_ERROR_REDACT = re.compile(
    r"https?://\S+|\b(?:bearer\s+)?(?:mistai|sk|pk|key|tok)[-_][A-Za-z0-9_-]{6,}",
    re.I,
)
ERROR_DETAIL_CHARS = 120


# ============================================================
# API ERROR WORDING
# ============================================================

def describe_api_error(response):
    """One plain sentence for a failed LLM response: the status code plus the
    body's "error"/"message" field (capped, URLs and key-like strings
    removed). Never headers, keys, URLs, the request text or a model name
    (it is shown, captioned and spoken). The caller decides what to do;
    nothing here retries or switches models."""
    status = getattr(response, "status_code", None)
    detail = ""
    try:
        body = response.json()
        if isinstance(body, dict):
            value = body.get("error") or body.get("message") or ""
            if isinstance(value, dict):
                value = value.get("message") or value.get("error") or ""
            detail = " ".join(_ERROR_REDACT.sub("[removed]", str(value)).split())
    except Exception:
        pass
    if len(detail) > ERROR_DETAIL_CHARS:
        detail = detail[: ERROR_DETAIL_CHARS - 3].rstrip() + "..."
    code = f"HTTP {status}" if status else "no status"
    reason = f"{code}: {detail}" if detail else code
    if status == 429:
        return f"The service is busy right now ({reason}). Try again in a moment."
    return f"The service request failed ({reason})."


# ============================================================
# SHARED BACKEND CONNECTION
# ============================================================
# Router, planner and agent calls reuse one kept-open HTTPS connection instead
# of a new TCP + TLS handshake per call (measured 2026-12-24: 106 -> 24 ms on
# /api/status). TLS verification is requests' default, as before; no cookies
# are kept. After SESSION_IDLE_S without a call the next one starts a new
# connection, so a call never lands on one the server has just closed.
SESSION_IDLE_S = 30.0
_REAL_POST = requests.post
_SESSION_LOCK = threading.Lock()
_SESSION = {"session": None, "used": 0.0}


def _backend_session(now=None):
    now = time.monotonic() if now is None else now
    with _SESSION_LOCK:
        s = _SESSION["session"]
        if s is None or now - _SESSION["used"] > SESSION_IDLE_S:
            # The old one is dropped, not closed: another thread may be mid-call.
            s = _SESSION["session"] = requests.Session()
            s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        _SESSION["used"] = now
        return s


# Title: POST to the backend on the shared connection
def backend_post(caller, url, **kwargs):
    """``caller`` is the calling module's ``requests``: when its post was
    replaced (tests, the --stub fence) that one is used."""
    if caller.post is not _REAL_POST:
        return caller.post(url, **kwargs)
    try:
        return _backend_session().post(url, **kwargs)
    finally:
        with _SESSION_LOCK:
            _SESSION["used"] = time.monotonic()     # idle time counts from the reply


# ============================================================
# BACKEND URL AND KEY
# ============================================================

class APIKeyManager:
    def __init__(self):
        self._api_key = os.environ.get("MISTAI_API_KEY", "")
        configured_backend = os.environ.get(
            "MISTAI_USE_BACKEND", "true" if API_MODE == "backend" else "false"
        )
        self._use_backend = configured_backend.strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        self._primary_api = PRIMARY_API
        self._fallback_api = FALLBACK_API

        if self._api_key:
            print("[APIKey] API key loaded from environment.")
        else:
            print("[APIKey] No API key found in environment. Backend fallback enabled.")
        print(provider_chain_line(self))

    def set_api_key(self, key):
        self._api_key = key
        print("[APIKey] API key updated.")
        PROVIDERS.reset()          # a new key: routes that rejected the old one are tried again

    def use_backend(self, enabled):
        self._use_backend = enabled
        print(f"[APIKey] Backend mode: {enabled}")

    def get_headers(self):
        if self._api_key:
            return {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            }
        return {"Content-Type": "application/json"}

    def get_api_url(self):
        if self._use_backend:
            return "https://mist-ai.fly.dev/api/chat"
        return self._primary_api

    def get_fallback_url(self):
        # The public backend endpoint is intentionally usable without a
        # bearer token.  Its /api/v1 fallback is not: trying it with no key
        # only turns a useful public-route error into a misleading 401.
        # Return no fallback in that configuration so callers can report the
        # original failure honestly.
        if self._use_backend and not self._api_key:
            return None
        return self._fallback_api

    @property
    def has_key(self):
        return self._api_key != ""


# ============================================================
# CRASH LOG
# ============================================================

# A native crash (an access violation, heap corruption 0xC0000374) kills the
# process with no Python traceback. faulthandler then writes the stack of
# every thread to crash.log in Mist's data folder (next to memory.db):
# function names, files and line numbers only, never values, so it holds no
# content. One handle stays open for the whole process (faulthandler writes
# to its file descriptor at crash time). It needs a real file: a frozen
# windowed app has no stderr at all. faulthandler takes one target, so the
# file replaces its stderr output (the run log never sees a native crash).
# Capped: a file past CRASH_LOG_MAX_BYTES at start becomes crash.1.log (the
# one before it is replaced) and a fresh crash.log starts.

_crash_log_file = None
CRASH_LOG_MAX_BYTES = 200_000


# ---- crash_log_dir: Mist's data folder, the one holding memory.db ----
def crash_log_dir():
    return os.path.dirname(os.path.abspath(memory_db_path()))


# ---- _cap_crash_log: start a fresh crash.log once it passed the cap ----
def _cap_crash_log(path, max_bytes=None):
    """Moves ``path`` to crash.1.log when it is over ``max_bytes``. True
    when it was moved; never raises."""
    limit = CRASH_LOG_MAX_BYTES if max_bytes is None else max_bytes
    try:
        if os.path.getsize(path) <= limit:
            return False
        os.replace(path, os.path.join(os.path.dirname(path), "crash.1.log"))
        return True
    except OSError:
        return False


def enable_crash_log(folder=None):
    """faulthandler for every thread into <folder>/crash.log (append, capped).
    The path, or "" when it could not be set up; never raises."""
    global _crash_log_file
    import faulthandler
    import time

    try:
        if _crash_log_file is None or _crash_log_file.closed:
            folder = folder or crash_log_dir()
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "crash.log")
            _cap_crash_log(path)
            f = open(path, "a", encoding="utf-8")
            f.write(f"--- process {os.getpid()} started {time.strftime('%Y-%m-%d %H:%M:%S')}"
                    f" (frozen: {'yes' if getattr(sys, 'frozen', False) else 'no'})\n")
            f.flush()
            _crash_log_file = f
        faulthandler.enable(file=_crash_log_file, all_threads=True)
        return _crash_log_file.name
    except Exception as e:
        print(f"[CrashLog] not enabled ({type(e).__name__})")
        return ""


# ============================================================
# COMTYPES CACHE
# ============================================================

# comtypes writes Python wrappers for COM type libraries (SAPI for pyttsx3's
# Windows voice, UIAutomationClient for pywinauto) into comtypes/gen on first
# use. It picks that folder with os.access(W_OK), which on Windows only looks
# at the read-only attribute, not the folder's permissions: under a Python
# installed for all users (C:\Python313, Program Files) it "passes", the write
# then fails with "[Errno 13] Permission denied" and pyttsx3 cannot start. A
# frozen build would write into its temporary unpack folder instead, lost on
# every run. configure_comtypes_cache puts ~/MistAI/comtypes_cache (probed by
# really creating a file there) first on comtypes.gen.__path__ and makes it
# comtypes' write target; modules already generated elsewhere are still found
# after it. When no folder is writable, comtypes generates in memory only.

_COMTYPES_STATE = {"mode": None}
# The user cache records the comtypes version that wrote it. Modules written
# by another version are moved aside (never deleted) into STALE_DIR, so the
# running comtypes regenerates them there; no admin rights are needed, and
# the all-users folder is never written.
COMTYPES_STAMP = ".comtypes-version"
COMTYPES_STALE_DIR = "stale"


def comtypes_cache_dir():
    return os.path.join(os.path.expanduser("~"), "MistAI", "comtypes_cache")


# ------------------------------------------------------------
# COMTYPES CACHE: STALE VERSION
# ------------------------------------------------------------

def retire_stale_comtypes_cache(folder, version):
    """When ``folder`` holds modules generated by another comtypes version
    (stamp differs, or modules with no stamp), move them into
    <folder>/stale/<old version>-<time>/ and stamp the current version.
    True when something was moved. Never raises."""
    import shutil
    import time

    if not version:
        return False
    stamp = os.path.join(folder, COMTYPES_STAMP)
    try:
        with open(stamp, encoding="utf-8") as f:
            old = f.read().strip()
    except Exception:
        old = ""
    moved = False
    try:
        if old != str(version):
            entries = [n for n in os.listdir(folder)
                       if n not in (COMTYPES_STAMP, COMTYPES_STALE_DIR) and not n.startswith(".probe-")]
            if entries:
                label = re.sub(r"[^0-9A-Za-z.]+", "_", old or "unknown")
                dest = os.path.join(folder, COMTYPES_STALE_DIR,
                                    f"{label}-{time.strftime('%Y%m%d-%H%M%S')}")
                os.makedirs(dest, exist_ok=True)
                for name in entries:
                    shutil.move(os.path.join(folder, name), os.path.join(dest, name))
                moved = True
            with open(stamp, "w", encoding="utf-8") as f:
                f.write(str(version))
    except Exception as e:
        print(f"[COMCache] stale cache check failed ({type(e).__name__})")
    if moved:
        print("[COMCache] modules from another comtypes version moved aside")
    return moved


def dir_is_writable(folder):
    """Whether a file can really be created in folder (a probe file, removed
    again); os.access is not enough on Windows. Never raises."""
    import tempfile

    try:
        fd, probe = tempfile.mkstemp(prefix=".probe-", dir=folder)
    except Exception:
        return False
    try:
        os.close(fd)
        os.remove(probe)
    except Exception:
        pass
    return True


def configure_comtypes_cache(folder=None, memory_only=False, comtypes_client=None,
                             gen_package=None, version=None, quiet=False):
    """Point comtypes at a user-writable cache; "dir", "memory" or "" (no
    comtypes, or not Windows). Safe to call more than once and after
    comtypes.client was imported (it reads comtypes.client.gen_dir at write
    time). Never raises. ``quiet``: no log line (the import-time call in
    core/__init__.py; main()'s call logs it into the run log).
    comtypes_client / gen_package / version: stand-ins (tests)."""
    try:
        if comtypes_client is None:
            if sys.platform != "win32":
                return ""
            import comtypes.client as comtypes_client
        if gen_package is None:
            import comtypes.gen as gen_package
        if version is None:
            version = getattr(sys.modules.get("comtypes"), "__version__", None)
    except Exception as e:
        if not quiet:
            print(f"[COMCache] comtypes not available ({type(e).__name__})")
        return ""
    mode = "memory"
    folder = folder or comtypes_cache_dir()
    try:
        if not memory_only:
            os.makedirs(folder, exist_ok=True)
            if dir_is_writable(folder):
                mode = "dir"
                retire_stale_comtypes_cache(folder, version)
        path = [p for p in list(gen_package.__path__)
                if os.path.normcase(os.path.abspath(p)) != os.path.normcase(os.path.abspath(folder))]
        if mode == "dir":
            gen_package.__path__ = [folder] + path
            comtypes_client.gen_dir = folder
        else:
            gen_package.__path__ = path
            comtypes_client.gen_dir = None             # comtypes: generate in memory
        import importlib

        importlib.invalidate_caches()
    except Exception as e:
        mode = "memory"
        try:
            comtypes_client.gen_dir = None
        except Exception:
            pass
        print(f"[COMCache] setup failed ({type(e).__name__})")
    if quiet:
        return mode
    if _COMTYPES_STATE["mode"] != mode:
        _COMTYPES_STATE["mode"] = mode
        print(f"[COMCache] generated COM modules: {'user cache' if mode == 'dir' else 'memory only'}")
    return mode


# ============================================================
# DESTRUCTIVE GUARD AND AUDIT TRAIL
# ============================================================
# core/guard.py holds input that would delete, erase or overwrite something
# (a Delete key on a file list, a click on a destructive button, Enter on a
# delete dialog, a deleting command). Protected locations need a second,
# explicit yes naming the path. All settings are read at call time.
#
# Protected locations, built at call time (core/guard.py protected_entries):
#   "tree" (the folder and everything inside it): MistAI's own repo (the
#     folder holding core/), every sibling of it whose name, letters and
#     digits only, starts with one of PROTECTED_NAME_PREFIXES (other MistAI
#     repos, backup zips, quarantine folders), MistAI's data folder (~/MistAI),
#     and every entry of MISTAI_PROTECTED_PATHS (";"-separated).
#   "root" (the folder itself and anything above it, not files inside):
#     the user profile, every drive root, the known folders
#     (PROTECTED_KNOWN_FOLDERS, OneDrive-redirected ones included), OneDrive
#     roots, the process's working directory and the workspace project root.
PROTECTED_NAME_PREFIXES = ("mistai",)
PROTECTED_KNOWN_FOLDERS = ("Desktop", "Personal", "My Pictures", "My Music", "My Video",
                           "{374DE290-123F-4565-9164-39C4925E467B}")   # Downloads
PROTECTED_PATHS_ENV = "MISTAI_PROTECTED_PATHS"

# Unattended runs (the scenario harness, live checks): a held action is
# refused without asking anyone.
UNATTENDED_ENV = "MISTAI_UNATTENDED"

# The local audit trail (core/audit.py): append-only JSONL, never uploaded.
# Rotation keeps the current file and one older one, each up to half the
# limits below, so about AUDIT_MAX_BYTES and AUDIT_MAX_DAYS in total.
AUDIT_PATH_ENV = "MISTAI_AUDIT_PATH"
AUDIT_MAX_BYTES = 5 * 1024 * 1024
AUDIT_MAX_DAYS = 7


def unattended_mode():
    """True when nobody can answer a question (MISTAI_UNATTENDED=1)."""
    return os.environ.get(UNATTENDED_ENV, "").strip().lower() in ("1", "true", "yes", "on")


# ask_mistai's input_mode for a task whose user is not at this PC: nobody can
# answer here, so its questions are never asked here and remembered approvals
# don't count (core/api.py AWAY TASKS). Without a module that can reach the
# user (Api._away_ask) every question gets no answer, which is never a yes.
AWAY_MODE = "away"


def away_task(api):
    """An away task holds the run gate now (_task_input_mode outlives its task)."""
    lock = getattr(api, "_agent_lock", None)
    return (getattr(api, "_task_input_mode", None) == AWAY_MODE
            and lock is not None and lock.locked())


def away_no_answer(api):
    """Counts a question an away task asked and got no answer to."""
    api._away_unanswered = getattr(api, "_away_unanswered", 0) + 1
    print("[Confirm] no answer: the user is away")


def away_answer(api, question, card=None, kind="confirm"):
    """The away user's answer, or None. api._away_ask(question, card, kind)
    reaches them; without it, or when it fails, nothing came. kind "confirm":
    exactly "yes" or "no", anything else is no answer; "text": their words."""
    ask, answer = getattr(api, "_away_ask", None), None
    if callable(ask):
        started = api._away_asking_since = time.monotonic()
        try:
            answer = ask(question, card, kind)
        except Exception as e:
            print(f"[Confirm] the away user was not asked ({type(e).__name__})")
        finally:
            api._away_asking_since = None
            api._away_waited = (getattr(api, "_away_waited", 0.0)
                                + time.monotonic() - started)
    if (not isinstance(answer, str) or not answer.strip()
            or (kind == "confirm" and answer not in ("yes", "no"))):
        away_no_answer(api)
        return None
    return answer


def away_waited(api):
    """Seconds this task has spent waiting for its away user."""
    since = getattr(api, "_away_asking_since", None)
    return getattr(api, "_away_waited", 0.0) + (time.monotonic() - since if since else 0.0)


def extra_protected_paths():
    """MISTAI_PROTECTED_PATHS entries (";"-separated), expanded."""
    raw = os.environ.get(PROTECTED_PATHS_ENV, "")
    return [os.path.expandvars(os.path.expanduser(p.strip())) for p in raw.split(";") if p.strip()]


def audit_path():
    """The audit file: MISTAI_AUDIT_PATH, else ~/MistAI/audit.jsonl."""
    return os.environ.get(AUDIT_PATH_ENV) or os.path.join(
        os.path.expanduser("~"), "MistAI", "audit.jsonl")


# ============================================================
# RISKY CONTROLS (ONE SHARED LIST)
# ============================================================
# The one definition of a control (button, link, menu item) whose activation
# cannot easily be taken back: it deletes/erases/overwrites, sends/publishes,
# buys/pays, or submits/confirms. Used by the agent's confirmation gate
# (tools.ToolRegistry.is_destructive: click text, a numbered control's or
# browser element's real name) and by the destructive guard (core/guard.py:
# clicked or focused control names, dialog buttons, typing onto a button).
# Plain "Clear" (Calculator), "Format" (a menu), "Replace" (find and replace),
# "Trash"/"Recycle Bin" alone (opening a folder) are not risky. Dialog
# SENTENCE wording ("cannot be undone") is a different check: guard.py
# DESTRUCTIVE_TEXT_RX.

_RISKY_DELETE = (
    r"delete|deleting|remove|erase|uninstall|discard|wipe|destroy|purge|shred"
    r"|permanently|overwrite|don'?t\s+save|do\s+not\s+save|reset"
    r"|move\s+to\s+(?:the\s+)?(?:recycle\s*bin|trash|bin)"
    r"|format\s+(?:the\s+)?(?:disk|drive|volume|partition)"
    r"|empty\s+(?:the\s+)?(?:recycle\s*bin|trash|bin|folder)"
    r"|clear\s+(?:all\s+)?(?:browsing\s+|site\s+|app\s+|user\s+)?data"
    r"|clear\s+(?:everything|cache|cookies|storage)"
    r"|replace\s+(?:the\s+)?(?:files?|existing|in\s+the\s+destination)"
)
_RISKY_SEND = r"send|post|publish"
_RISKY_BUY = r"buy|purchase|pay|place\s+order"
_RISKY_SUBMIT = r"submit|confirm|unsubscribe|unfollow|block"
RISKY_CONTROL_RX = re.compile(
    rf"\b(?:{_RISKY_DELETE}|{_RISKY_SEND}|{_RISKY_BUY}|{_RISKY_SUBMIT})\b", re.IGNORECASE)
# Buttons that back out: never risky, even on a delete dialog.
SAFE_CONTROL_RX = re.compile(
    r"^\s*(?:cancel|no|close|keep(?:\s+\w+){0,2}|back|not\s+now|never\s?mind|skip|abort"
    r"|(?:don'?t|do\s+not)\s+(?:delete|remove|erase|uninstall|discard|overwrite|replace"
    r"|send|post|buy|pay))\s*[.!]?\s*$",
    re.IGNORECASE,
)
_RISK_EFFECTS = (
    (re.compile(rf"\b(?:{_RISKY_DELETE})\b", re.IGNORECASE), "delete or remove something"),
    (re.compile(rf"\b(?:{_RISKY_SEND})\b", re.IGNORECASE), "send or publish something"),
    (re.compile(rf"\b(?:{_RISKY_BUY})\b", re.IGNORECASE), "buy or pay for something"),
)


# Title: is a control name safe (backs out)?
def is_safe_control(name):
    """A name that only backs out (Cancel, No, Keep, Don't delete)."""
    return bool(SAFE_CONTROL_RX.match(str(name or "")))


# Title: is a control name or click text risky?
def is_risky_control(name):
    """True when activating a control with this name (or clicking this
    text) may delete, send, buy or submit something; a backing-out name
    never is."""
    text = str(name or "")
    return bool(text) and not is_safe_control(text) and bool(RISKY_CONTROL_RX.search(text))


# Title: plain words for what a risky control may do
def risky_control_effect(name):
    """'delete or remove something' / 'send or publish something' / 'buy or
    pay for something' / 'submit, confirm or change something' (questions)."""
    text = str(name or "")
    for rx, effect in _RISK_EFFECTS:
        if rx.search(text):
            return effect
    return "submit, confirm or change something"


# ============================================================
# SENSITIVE FIELDS (ONE SHARED CHECK)
# ============================================================
# MistAI never types into a password, PIN, one-time code, card security code,
# card number or social security number field, in any app or web page: the
# user types those themselves. One check for every path that puts text into
# a field (type_text / type_search and paste or character keys through the
# guard; browser_fill and browser_press_key in MistAI's browser). Inputs:
# the UIA password flag or a web input's type, its autocomplete token, and
# its names (UIA name, label, placeholder, name/id attributes, aria-label).

_SENSITIVE_AUTOCOMPLETE = {
    "current-password": "password", "new-password": "password",
    "one-time-code": "one-time code", "cc-number": "card number",
    "cc-csc": "card security code",
}
_SENSITIVE_NAME_RULES = (
    (re.compile(r"\b(?:pass\s?(?:word|wd|phrase)|pwd)\b"), "password"),
    (re.compile(r"\b(?:otp|totp|2fa|mfa|one\s?time\s?(?:pass\s?code|password|code|pin)"
                r"|verification\s?code|verify\s?code|auth(?:entication|enticator)?\s?code"
                r"|security\s?code|sms\s?code|access\s?code|passcode)\b"), "one-time code"),
    (re.compile(r"\b(?:cvv2?|cvc2?|csc|card\s?verification(?:\s?(?:value|code|number))?)\b"),
     "card security code"),
    (re.compile(r"\b(?:card\s?(?:number|num|no)|cc\s?(?:number|num)|cardnumber)\b"),
     "card number"),
    (re.compile(r"\b(?:ssn|social\s?security(?:\s?(?:number|no))?|social\s?insurance\s?number)\b"),
     "social security number"),
    (re.compile(r"\b(?:pin|pin\s?number)\b"), "PIN"),
)


# Title: a field name as plain lower-case words
def _field_words(text):
    """camelCase, snake_case and kebab-case split into lower-case words."""
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text or ""))
    t = re.sub(r"[_\-.:\[\]#*()]+", " ", t)
    return " ".join(t.lower().split())


# Title: which sensitive kind a field is, if any
def sensitive_field_kind(*names, input_type="", autocomplete="", is_password=False):
    """'password' | 'PIN' | 'one-time code' | 'card security code' | 'card
    number' | 'social security number' when the field must not be typed
    into by MistAI, else "". ``names``: any of the field's names (label,
    placeholder, UIA name, name/id/aria-label attributes)."""
    if is_password or str(input_type or "").strip().lower() == "password":
        return "password"
    for token in str(autocomplete or "").lower().split():
        if token in _SENSITIVE_AUTOCOMPLETE:
            return _SENSITIVE_AUTOCOMPLETE[token]
    for name in names:
        words = _field_words(name)
        if not words:
            continue
        for rx, kind in _SENSITIVE_NAME_RULES:
            if rx.search(words):
                return kind
    return ""


# Title: the model-facing refusal for a sensitive field
def sensitive_field_refusal(kind, where="this field"):
    """NOT SENT/NOT FILLED wording: nothing typed; the user types it."""
    return (f"NOT SENT: {where} is a {kind or 'sensitive'} field; MistAI never types "
            f"passwords, PINs, one-time codes, card numbers or security codes. Nothing was "
            f"typed. Tell the user to type it themselves (ask_user if you need to wait for "
            f"them), then continue.")


# ============================================================
# NEVER-READ APPS
# ============================================================
# Settings > Privacy & Data "Never-read apps" (user_profile row
# NEVER_READ_PROFILE_KEY, a JSON list; default empty): process names whose
# windows MistAI never reads or screenshots, by any path (questions and
# tasks alike). Matched with process_matches (exact, never substrings);
# UWP apps through their ApplicationFrameHost children like
# live_state.window_belongs_to. The list lives here in memory (Api loads the
# saved row at start and on every change); never_read(hwnd) is cached per
# top-level window for NEVER_READ_CACHE_S. Every read path asks it:
# captures black out never_read_rects() (mask_never_read; a lookup failure
# blacks out the whole frame), UIA text, control lists, type read-back and
# click-effect probes return nothing, and titles become never_read_label().
# Input still works; a read that was refused says NEVER_READ_RESULT. The
# destructive guard still reads dialog/button names locally (never sent,
# stored or logged). MistAI's own windows and its Playwright browser are
# never on the list (they are MistAI's, not the user's app). Logs carry
# counts only, never names or titles.
NEVER_READ_PROFILE_KEY = "never_read_apps"
NEVER_READ_MAX = 30
NEVER_READ_NAME_MAX = 60
NEVER_READ_CACHE_S = 2.0
NEVER_READ_AUDIT = "(never-read app)"
NEVER_READ_RESULT = "NOT READ: this window belongs to an app on the user's never-read list."
_NEVER_READ_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .+_\-]*$")
_GA_ROOT = 2

_never_read_lock = threading.Lock()
_never_read_state = {"apps": (), "cache": {}, "masked": 0,
                     # NEVER-READ WEBSITES: the list, MistAI's browser page's
                     # matched entry ("" = none) and that page's address (memory only).
                     "sites": (), "site": "", "browser_url": ""}


def _never_read_active():
    """Anything to check: never-read apps listed, or MistAI's browser is on a
    never-read site now."""
    return bool(_never_read_state["apps"] or _never_read_state["site"])


def _never_read_name(raw):
    """One list entry as stored: whitespace collapsed, quotes off, lower
    case, ".exe" dropped; "" when it is not a plausible process name."""
    name = " ".join(str(raw or "").split()).strip(" \"'`").lower()
    if name.endswith(".exe"):
        name = name[:-4].rstrip()
    if (not name or len(name) > NEVER_READ_NAME_MAX or not _NEVER_READ_NAME_RX.match(name)
            or len(normalize_process_name(name)) < 2):
        return ""
    return name


def clean_never_read_apps(names):
    """(list, None) or (None, error label): "name" (an entry that is not a
    process name), "limit" (over NEVER_READ_MAX). Repeats (by normalized
    process name) are dropped; order kept."""
    if isinstance(names, str):
        names = [names]
    out, seen = [], set()
    for raw in names or []:
        name = _never_read_name(raw)
        if not name:
            return None, "name"
        key = normalize_process_name(name)
        if key not in seen:
            seen.add(key)
            out.append(name)
    if len(out) > NEVER_READ_MAX:
        return None, "limit"
    return out, None


def never_read_apps():
    """The current never-read list (a copy)."""
    return list(_never_read_state["apps"])


def set_never_read_apps(names):
    """Validate and use a new list (the caller saves it). (list, None) or
    (None, error label); a refused list leaves the current one in place."""
    cleaned, error = clean_never_read_apps(names)
    if error:
        return None, error
    with _never_read_lock:
        _never_read_state["apps"] = tuple(cleaned)
        _never_read_state["cache"] = {}
    return cleaned, None


def load_never_read_apps(saved):
    """Use the saved row (JSON list text, or a list). Bad entries are
    skipped and the cap applied, so a damaged row never blocks start-up.
    Returns the list now in use."""
    try:
        items = json.loads(saved) if isinstance(saved, str) else list(saved or [])
    except Exception:
        items = []
    names = [n for n in (_never_read_name(x) for x in items if isinstance(x, str)) if n]
    cleaned, _ = clean_never_read_apps(names[:NEVER_READ_MAX])
    set_never_read_apps(cleaned or [])
    return never_read_apps()


def _window_process_names(hwnd):
    """{pid: process name} for a top-level window: its own process, plus the
    child windows' processes of a UWP ApplicationFrameWindow."""
    import psutil
    import win32gui
    import win32process

    pids = {win32process.GetWindowThreadProcessId(hwnd)[1]}
    if win32gui.GetClassName(hwnd) == "ApplicationFrameWindow":
        def _child(c, _):
            pids.add(win32process.GetWindowThreadProcessId(c)[1])
            return True
        try:
            win32gui.EnumChildWindows(hwnd, _child, None)
        except Exception:
            pass
    names = {}
    for pid in pids:
        try:
            names[pid] = psutil.Process(pid).name()
        except Exception:
            pass
    return names


def _is_mistai_browser_pid(pid):
    """MistAI's own Playwright Firefox (its exe lives under a Playwright
    folder). Unknown = not MistAI's."""
    try:
        import psutil

        exe = psutil.Process(pid).exe().lower()
        return any(h in exe for h in ("ms-playwright", ".local-browsers"))
    except Exception:
        return False


def _never_read_match(hwnd):
    """The list entry a top-level window belongs to, else "". MistAI's own
    browser is never matched as an app; while its page is on a never-read
    site (NEVER-READ WEBSITES) its windows match as "site:<entry>"."""
    apps = _never_read_state["apps"]
    site = _never_read_state["site"]
    for pid, proc in _window_process_names(hwnd).items():
        if is_self_process(proc, pid):
            continue
        if site and _is_mistai_browser_pid(pid):
            return "site:" + site
        for app in apps:
            if process_matches(app, proc) and not _is_mistai_browser_pid(pid):
                return app
    return ""


def _never_read_lookup(hwnd):
    """(matched entry or "") for hwnd's top-level window, cached
    NEVER_READ_CACHE_S. A failed lookup counts as never-read (fail closed)."""
    if not _never_read_active() or not hwnd:
        return ""
    try:
        import win32gui

        root = win32gui.GetAncestor(int(hwnd), _GA_ROOT) or int(hwnd)
    except Exception:
        root = hwnd
    now = time.monotonic()
    with _never_read_lock:
        hit = _never_read_state["cache"].get(root)
    if hit and now - hit[0] < NEVER_READ_CACHE_S:
        return hit[1]
    try:
        match = _never_read_match(root)
    except Exception:
        match = "unknown app"
    with _never_read_lock:
        cache = _never_read_state["cache"]
        if len(cache) > 512:
            cache.clear()
        cache[root] = (now, match)
    return match


def never_read(hwnd):
    """True when hwnd (or its top-level window) belongs to a never-read app."""
    return bool(_never_read_lookup(hwnd))


def never_read_label(hwnd):
    """What prompts, results and logs show instead of such a window's
    title: the app's entry from the user's own list, never the title."""
    match = _never_read_lookup(hwnd)
    if match.startswith("site:"):
        return never_read_site_label(match[5:])
    return f"[never-read app: {match}]" if match else ""


def never_read_result(hwnd=None):
    """The NOT READ result for a refused read of hwnd: the site wording when
    it is MistAI's browser on a never-read site, else the app wording."""
    if hwnd and _never_read_lookup(hwnd).startswith("site:"):
        return NEVER_READ_SITE_RESULT
    return NEVER_READ_RESULT


def safe_title(hwnd, title):
    """``title``, or never_read_label(hwnd) for a never-read window."""
    return never_read_label(hwnd) or title


def never_read_windows():
    """[(hwnd, rect)] of the visible, not minimized top-level windows of
    never-read apps; [] with an empty list; None when they could not be
    enumerated (the caller fails closed)."""
    if not _never_read_active():
        return []
    try:
        import win32gui

        found = []

        def _cb(h, _):
            if win32gui.IsWindowVisible(h) and not win32gui.IsIconic(h) and never_read(h):
                found.append((h, tuple(win32gui.GetWindowRect(h))))
            return True

        win32gui.EnumWindows(_cb, None)
        return found
    except Exception:
        return None


def never_read_rects():
    """The screen rects (l, t, r, b) to black out; None = enumeration failed."""
    wins = never_read_windows()
    return None if wins is None else [r for _h, r in wins]


def _image_size(img):
    if hasattr(img, "size") and isinstance(getattr(img, "size"), tuple):
        return img.size                                   # PIL: (w, h)
    return int(img.shape[1]), int(img.shape[0])           # numpy: rows, cols


def _blacken(img, box):
    l, t, r, b = box
    if r <= l or b <= t:
        return
    if hasattr(img, "paste"):
        bands = len(img.getbands())
        img.paste(0 if bands == 1 else (0,) * bands, (l, t, r, b))
    else:
        img[t:b, l:r] = 0


def mask_never_read(img, rects=None, screen_size=None):
    """Black out never-read windows in a primary-screen capture (a PIL image
    or a numpy array, changed in place and returned). Rects are scaled when
    the capture and the screen metrics differ. With a non-empty list and no
    rects (enumeration failed) the whole frame is blacked out. Never
    raises; over-masking (a window on top of a masked one) is accepted."""
    if img is None or not _never_read_active():
        return img
    try:
        rects = never_read_rects() if rects is None else rects
        w, h = _image_size(img)
        if rects is None:
            _blacken(img, (0, 0, w, h))
            print("[NeverRead] window lookup failed -- whole frame blacked out")
            return img
        if screen_size is None:
            try:
                import win32api

                screen_size = (win32api.GetSystemMetrics(0), win32api.GetSystemMetrics(1))
            except Exception:
                screen_size = (w, h)
        sx = w / max(1, screen_size[0])
        sy = h / max(1, screen_size[1])
        for l, t, r, b in rects:
            box = (max(0, int(l * sx)), max(0, int(t * sy)),
                   min(w, int(r * sx + 0.999)), min(h, int(b * sy + 0.999)))
            _blacken(img, box)
        if len(rects) != _never_read_state["masked"]:
            _never_read_state["masked"] = len(rects)
            print(f"[NeverRead] {len(rects)} window(s) blacked out of captures")
    except Exception as e:
        try:
            w, h = _image_size(img)
            _blacken(img, (0, 0, w, h))
        except Exception:
            pass
        print(f"[NeverRead] mask failed ({type(e).__name__}) -- whole frame blacked out")
    return img


# ============================================================
# NEVER-READ WEBSITES
# ============================================================
# Settings > Privacy & Data "Never-read websites" (user_profile row
# NEVER_READ_SITES_PROFILE_KEY, a JSON list of hosts; default empty, at most
# NEVER_READ_SITES_MAX). Matched by domain only: the exact host or a
# subdomain of it (host == entry or host ends with "." + entry; never a
# substring, never a title), against the exact address of MistAI's own
# Playwright browser page. The user's own browsers cannot be checked by
# address (only by listing the whole browser as a never-read app).
# BrowserSession publishes its current page's address (set_browser_page)
# after every action, navigation event (redirects included) and once a
# second while idle; while it matches, MistAI's browser windows count as
# never-read through never_read(hwnd) (label "[never-read site: <entry>]"),
# so every hwnd read path (captures, UIA, titles, audit) treats them like a
# never-read app's, and the browser's own reads check the page address
# again on its worker before and after reading. Navigation, tabs, back and
# close still work; reads say NEVER_READ_SITE_RESULT. redact_sites() turns
# such an address in any text into the label (host only). Logs: counts and
# fixed labels only, never hosts or addresses.
NEVER_READ_SITES_PROFILE_KEY = "never_read_sites"
NEVER_READ_SITES_MAX = 30
NEVER_READ_SITE_RESULT = ("NOT READ: this site is on your never-read list. I can open it but "
                          "not see it; you take it from here.")
_SITE_HOST_RX = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
                           r"(?=[a-z0-9-]*[a-z])[a-z0-9-]{2,63}$")
_SITE_IN_TEXT_RX = re.compile(
    r"(?:\b[a-z][a-z0-9+.\-]*://)?(?<![\w.@-])(?:[a-z0-9-]+\.)+[a-z0-9-]{2,63}\b"
    r"(?::\d{1,5})?(?:[/?#](?:[^\s\"'<>()\[\]]*[^\s\"'<>()\[\].,;:!?])?)?", re.I)


def normalize_site(raw):
    """A typed domain or a pasted URL as a list entry: its host, lower case,
    "www." and a trailing dot dropped; "" when it is not a domain name
    (an IP address, localhost, a file path, an empty or bad value)."""
    text = " ".join(str(raw or "").split()).strip(" \"'`<>").lower()
    if not text or " " in text:
        return ""
    if "://" not in text:
        if ":" in text.split("/", 1)[0] and not re.match(r"^[^:/]+:\d+(?:/|$)", text):
            return ""                        # about:blank, mailto:..., a drive path
        text = "http://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        if parts.scheme not in ("http", "https"):
            return ""
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    if len(host) > 253 or not _SITE_HOST_RX.match(host):
        return ""
    return host


def clean_never_read_sites(items):
    """(list, None) or (None, error label): "site" (not a domain or URL),
    "limit" (over NEVER_READ_SITES_MAX). Repeats are dropped; order kept."""
    if isinstance(items, str):
        items = [items]
    out = []
    for raw in items or []:
        host = normalize_site(raw)
        if not host:
            return None, "site"
        if host not in out:
            out.append(host)
    if len(out) > NEVER_READ_SITES_MAX:
        return None, "limit"
    return out, None


def site_match(url):
    """The list entry an address (or a bare host) is on, else "". Domain
    only: exact host or a subdomain; http(s) only; never a substring."""
    sites = _never_read_state["sites"]
    if not sites or not url:
        return ""
    text = str(url).strip()
    try:
        if "://" in text:
            parts = urllib.parse.urlsplit(text)
            if parts.scheme.lower() not in ("http", "https"):
                return ""
            host = (parts.hostname or "").rstrip(".").lower()
        else:
            host = normalize_site(text)
    except ValueError:
        return ""
    if not host:
        return ""
    for entry in sites:
        if host == entry or host.endswith("." + entry):
            return entry
    return ""


def never_read_site_label(entry):
    """What prompts, results, the audit and last-result items show instead of
    a never-read site's address or title: its host only."""
    return f"[never-read site: {entry}]"


def never_read_sites():
    """The current never-read websites list (a copy)."""
    return list(_never_read_state["sites"])


def _set_site_state(sites=None, url=None):
    """Under no lock held: update the list and/or the browser page address and
    recompute the match; the window cache is cleared when it changed."""
    with _never_read_lock:
        if sites is not None:
            _never_read_state["sites"] = tuple(sites)
        if url is not None:
            _never_read_state["browser_url"] = str(url or "")
        prev = _never_read_state["site"]
    match = site_match(_never_read_state["browser_url"])
    with _never_read_lock:
        _never_read_state["site"] = match
        if match != prev:
            _never_read_state["cache"] = {}
            _never_read_state["masked"] = -1
    if bool(match) != bool(prev):
        print("[NeverRead] MistAI's browser " + ("is on a never-read site" if match
                                                  else "left the never-read site"))
    return match


def set_never_read_sites(items):
    """Validate and use a new websites list (the caller saves it). (list,
    None) or (None, error label); a refused list leaves the current one."""
    cleaned, error = clean_never_read_sites(items)
    if error:
        return None, error
    _set_site_state(sites=cleaned)
    return cleaned, None


def load_never_read_sites(saved):
    """Use the saved row (JSON list text, or a list); bad entries skipped and
    the cap applied, so a damaged row never blocks start-up."""
    try:
        items = json.loads(saved) if isinstance(saved, str) else list(saved or [])
    except Exception:
        items = []
    hosts = []
    for x in items if isinstance(items, list) else []:
        h = normalize_site(x) if isinstance(x, str) else ""
        if h and h not in hosts:
            hosts.append(h)
    _set_site_state(sites=hosts[:NEVER_READ_SITES_MAX])
    return never_read_sites()


def set_browser_page(url):
    """MistAI's browser's current page address (BrowserSession, after every
    action and navigation event; "" when it closed). Returns the matched
    entry or ""."""
    return _set_site_state(url=url or "")


def browser_site():
    """The entry MistAI's browser page is on now ("" = none), as last
    published."""
    return _never_read_state["site"]


def redact_sites(text):
    """``text`` with every address or host on a never-read site replaced by
    its label (host only: no path or query). Unchanged with an empty list."""
    if not text or not _never_read_state["sites"]:
        return text

    def _sub(m):
        entry = site_match(m.group(0)) if "://" in m.group(0) else site_match(
            normalize_site(m.group(0)))
        return never_read_site_label(entry) if entry else m.group(0)

    try:
        return _SITE_IN_TEXT_RX.sub(_sub, str(text))
    except Exception:
        return str(text)

