# ============================================================
# WELCOME HOME MODULE
# ============================================================
#
# The "Welcome home" routine's pure parts: a user-configured trigger phrase
# (one selected preset or a custom phrase) runs a fixed routine OUTSIDE the
# agent (core/api.py WELCOME HOME section): a short greeting, the user's open
# list (by default VS Code on the last workspace; apps, folders and websites
# can be added) and a recap of what the user was last working on. Nothing
# here touches the agent, its action menu or its system prompt.
#
# Everything in this module is pure or read-only: settings validation,
# phrase matching, the work-notes readers (VS Code's own storage file, VS
# Code's window title, read-only git), the recap wording, and the double-clap
# detector fed with raw microphone chunks (no audio is kept, nothing is sent).
# Logs carry labels and numbers only, never the phrase, a project name, a
# path, a branch or a commit subject.
#
# SECTION INDEX
#   1. SETTINGS DEFAULTS
#   2. SETTINGS VALIDATION
#   3. TRIGGER PHRASE IN USE
#   4. PHRASE NORMALIZATION
#   5. PHRASE MATCHING
#   6. WORK NOTES LIMITS
#   7. VS CODE STORAGE READER
#   8. VS CODE WINDOW TITLE
#   9. READ-ONLY GIT SUMMARY
#   10. WORK NOTES RECORD
#   11. RECAP TEXT
#   12. OPEN LIST
#   13. WELCOME RECAP
#   14. CLAP DETECTOR SETTINGS
#   15. CLAP DETECTOR
#   16. CLAP TAP STREAM
#   17. CLAP COST METER
#   18. INPUT CLIPPING WATCH
#   19. TRIGGER GATE
#   20. BRIEFING TEXT
# ============================================================

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime


# ============================================================
# SETTINGS DEFAULTS
# ============================================================

# One user_profile row (PROFILE_KEY) holds the whole section as JSON. The
# trigger presets are the user's choice of words, not routing rules: only the
# SELECTED one (or the custom phrase, when set) is listened for.
PROFILE_KEY = "welcome_home"
NOTES_KEY = "work_notes"

PRESETS = {"home": "I'm home", "daddy": "Daddy's home", "mommy": "Mommy's home"}
PRESET_ORDER = ("home", "daddy", "mommy")
DEFAULT_RESPONSES = {
    "home": "Welcome home. Good to have you back.",
    "daddy": "Welcome home, Dad. Good to have you back.",
    "mommy": "Welcome home, Mom. Good to have you back.",
    "custom": "Welcome home. Good to have you back.",
}
CLAP_SENSITIVITIES = ("low", "medium", "high")

DEFAULTS = {
    "enabled": True,             # only fires when the phrase is typed or said
    "preset": "home",
    "custom_phrase": "",         # when set, it replaces the preset
    "responses": {},             # edited spoken lines, by preset id or "custom"
    "open_vscode": True,         # "Open my list and recap" (the old "Open VS Code and recap")
    "speak_details": False,      # file/commit details on screen only by default
    "listen_at_launch": False,   # "Start listening when MistAI starts"
    "clap_only": False,          # claps only: nothing goes to the speech service
    "clap_sensitivity": "medium",
    "clap_and_phrase": False,    # "Require clap AND phrase": both within COMBO_S
    # The open list (OPEN LIST section): what the routine opens, in order.
    # The default is today's behavior: the last VS Code project only.
    "open_items": [{"kind": "vscode"}],
    # What the on-screen recap shows (WELCOME RECAP section). All on.
    "recap": {"notes": True, "reminders": True, "unfinished": True},
}
_BOOL_KEYS = ("enabled", "open_vscode", "speak_details", "listen_at_launch", "clap_only",
              "clap_and_phrase")
# Clap-only mode and "Require clap AND phrase" exclude each other (the phrase
# needs the speech service): turning one on turns the other off.
_EXCLUSIVE = (("clap_only", "clap_and_phrase"), ("clap_and_phrase", "clap_only"))

PHRASE_MAX_CHARS = 40
RESPONSE_MAX_CHARS = 200
PHRASE_MIN_WORDS = 2             # a one-word trigger would fire on ordinary speech


# ============================================================
# SETTINGS VALIDATION
# ============================================================

def _clean_line(text, limit):
    """One line of plain text: newlines and runs of spaces collapsed, cut."""
    return " ".join(str(text or "").split())[:limit]


def settings_from_saved(raw):
    """The full settings dict from the saved JSON text (or a dict). Anything
    missing, unreadable or invalid takes its default. Never raises."""
    data = {}
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    out = dict(DEFAULTS)
    out["responses"] = {}
    out["open_items"] = (open_items_from_saved(data["open_items"]) if "open_items" in data
                         else default_open_items())
    out["recap"] = recap_parts_from_saved(data.get("recap"))
    for key in _BOOL_KEYS:
        if isinstance(data.get(key), bool):
            out[key] = data[key]
    if data.get("preset") in PRESETS:
        out["preset"] = data["preset"]
    phrase = _clean_line(data.get("custom_phrase"), PHRASE_MAX_CHARS)
    if phrase and phrase_problem(phrase) is None:
        out["custom_phrase"] = phrase
    if data.get("clap_sensitivity") in CLAP_SENSITIVITIES:
        out["clap_sensitivity"] = data["clap_sensitivity"]
    responses = data.get("responses")
    if isinstance(responses, dict):
        for key, value in responses.items():
            if key in DEFAULT_RESPONSES:
                line = _clean_line(value, RESPONSE_MAX_CHARS)
                if line:
                    out["responses"][key] = line
    if out["clap_only"] and out["clap_and_phrase"]:
        out["clap_and_phrase"] = False      # clap-only wins over a hand-edited row
    return out


def phrase_problem(phrase):
    """Why a custom phrase cannot be used, or None. Empty is allowed (the
    preset is used then)."""
    text = _clean_line(phrase, PHRASE_MAX_CHARS + 1)
    if not text:
        return None
    if len(text) > PHRASE_MAX_CHARS:
        return f"Keep the phrase under {PHRASE_MAX_CHARS} characters."
    if len(phrase_tokens(text)) < PHRASE_MIN_WORDS:
        return "Use at least two words, so ordinary speech does not set it off."
    return None


def apply_update(current, changes):
    """(new_settings, error). ``changes`` is a dict from the Settings page;
    unknown keys are ignored, a bad value refuses the whole update."""
    new = settings_from_saved(current)
    if not isinstance(changes, dict):
        return new, "Nothing to save."
    for key in _BOOL_KEYS:
        if key in changes:
            if not isinstance(changes[key], bool):
                return settings_from_saved(current), "Could not save this setting."
            new[key] = changes[key]
    if changes.get("clap_only") is True and changes.get("clap_and_phrase") is True:
        return settings_from_saved(current), (
            "Clap-only mode and Require clap and phrase can't both be on.")
    for key, other in _EXCLUSIVE:
        if changes.get(key) is True:
            new[other] = False
    if "preset" in changes:
        if changes["preset"] not in PRESETS:
            return settings_from_saved(current), "Unknown preset."
        new["preset"] = changes["preset"]
    if "custom_phrase" in changes:
        problem = phrase_problem(changes["custom_phrase"])
        if problem:
            return settings_from_saved(current), problem
        new["custom_phrase"] = _clean_line(changes["custom_phrase"], PHRASE_MAX_CHARS)
    if "clap_sensitivity" in changes:
        if changes["clap_sensitivity"] not in CLAP_SENSITIVITIES:
            return settings_from_saved(current), "Unknown sensitivity."
        new["clap_sensitivity"] = changes["clap_sensitivity"]
    if "response" in changes:
        # The response box edits the line of the trigger in use (after any
        # preset / custom change in the same update). Empty = the default.
        line = _clean_line(changes["response"], RESPONSE_MAX_CHARS + 1)
        if len(line) > RESPONSE_MAX_CHARS:
            return settings_from_saved(current), (
                f"Keep the response under {RESPONSE_MAX_CHARS} characters.")
        key = trigger_key(new)
        if line and line != DEFAULT_RESPONSES[key]:
            new["responses"][key] = line
        else:
            new["responses"].pop(key, None)
    if "open_items" in changes:
        # The Settings list only reorders or removes here; adding goes through
        # add_open_item (the Api checks the folder / app first).
        items, problem = reorder_open_items(new["open_items"], changes["open_items"])
        if problem:
            return settings_from_saved(current), problem
        new["open_items"] = items
    if "recap" in changes:
        parts = changes["recap"]
        if not isinstance(parts, dict) or any(
                k not in RECAP_PARTS or not isinstance(v, bool) for k, v in parts.items()):
            return settings_from_saved(current), "Could not save this setting."
        new["recap"] = dict(new["recap"], **parts)
    return new, None


# ============================================================
# TRIGGER PHRASE IN USE
# ============================================================

def trigger_key(settings):
    """"custom" when a custom phrase is set, else the selected preset id."""
    return "custom" if settings.get("custom_phrase") else settings.get("preset", "home")


def active_phrase(settings):
    """The one phrase listened for: the custom phrase when set, else the
    selected preset's (never the other presets)."""
    return settings.get("custom_phrase") or PRESETS.get(settings.get("preset"), PRESETS["home"])


def response_for(settings):
    """The spoken response of the trigger in use (edited, else its default)."""
    key = trigger_key(settings)
    return (settings.get("responses") or {}).get(key) or DEFAULT_RESPONSES[key]


# ============================================================
# PHRASE NORMALIZATION
# ============================================================

# Typographic apostrophes and accents typed or returned by speech-to-text.
_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'",
                              "ʼ": "'", "′": "'"})
# English contractions -> (full word, the letters a dropped apostrophe leaves
# fused to the word before: "daddys", "im"). Grammar, not trigger phrases.
_CONTRACTIONS = (("n't", "not"), ("'s", "is"), ("'m", "am"), ("'re", "are"),
                 ("'ve", "have"), ("'ll", "will"), ("'d", "would"))
_FUSED = {"is": "s", "am": "m", "are": "re", "have": "ve", "will": "ll",
          "would": "d", "not": "nt"}


def phrase_tokens(text):
    """Words of ``text`` for comparison: lower case, apostrophe variants
    unified, punctuation dropped, contractions expanded ("daddy's" ->
    "daddy is"). There is no wake-word lead-in: the whole utterance counts."""
    t = str(text or "").translate(_APOSTROPHES).lower()
    t = re.sub(r"[^a-z0-9'\s]", " ", t)
    out = []
    for word in t.split():
        word = word.strip("'")
        if not word:
            continue
        for short, full in _CONTRACTIONS:
            if word.endswith(short) and len(word) > len(short):
                out.extend([word[: -len(short)], full])
                break
        else:
            out.append(word.replace("'", ""))
    return out


# ============================================================
# PHRASE MATCHING
# ============================================================

def tokens_match(phrase, heard):
    """True when the heard words are exactly the phrase's words, allowing a
    contraction written without its apostrophe ("daddys" = "daddy is", "im"
    = "i am") on either side. Whole utterance only: "I'm home sick, email my
    teacher" is not "I'm home"."""
    i = j = 0
    while i < len(phrase) and j < len(heard):
        if phrase[i] == heard[j]:
            i, j = i + 1, j + 1
        elif (i + 1 < len(phrase) and phrase[i + 1] in _FUSED
              and heard[j] == phrase[i] + _FUSED[phrase[i + 1]]):
            i, j = i + 2, j + 1
        elif (j + 1 < len(heard) and heard[j + 1] in _FUSED
              and phrase[i] == heard[j] + _FUSED[heard[j + 1]]):
            i, j = i + 1, j + 2
        else:
            return False
    return i == len(phrase) and j == len(heard)


def phrase_matches(settings, text):
    """The trigger kind ("preset" or "custom") when ``text`` is the phrase in
    use and the feature is on, else None."""
    if not settings or not settings.get("enabled"):
        return None
    phrase = phrase_tokens(active_phrase(settings))
    heard = phrase_tokens(text)
    if phrase and heard and tokens_match(phrase, heard):
        return "custom" if settings.get("custom_phrase") else "preset"
    return None


# ============================================================
# WORK NOTES LIMITS
# ============================================================

# Size caps for every stored field (the whole record stays well under 1 KB).
NOTE_PATH_MAX = 260
NOTE_NAME_MAX = 80
NOTE_BRANCH_MAX = 80
NOTE_SUBJECT_MAX = 120
NOTE_HASH_MAX = 12
STORAGE_MAX_BYTES = 8 * 1024 * 1024      # VS Code's storage.json; bigger = skipped
GIT_TIMEOUT_S = 3.0
VSCODE_APP_DIR = "Code"                  # %APPDATA%\Code (stable VS Code)


# ============================================================
# VS CODE STORAGE READER
# ============================================================

def vscode_storage_path(appdata=None):
    """%APPDATA%\\Code\\User\\globalStorage\\storage.json, or None without
    APPDATA. Read-only."""
    base = appdata if appdata is not None else os.environ.get("APPDATA", "")
    if not base:
        return None
    return os.path.join(base, VSCODE_APP_DIR, "User", "globalStorage", "storage.json")


def _file_uri_to_path(uri):
    """A local folder path from a file:/// URI, else None (remote, WSL...)."""
    if not isinstance(uri, str) or not uri.lower().startswith("file:///"):
        return None
    path = urllib.parse.unquote(urllib.parse.urlparse(uri).path or "")
    if re.match(r"^/[A-Za-z]:/", path):
        path = path[1:]
    path = path.replace("/", os.sep)
    return path[:NOTE_PATH_MAX] if path else None


def vscode_folders(path=None):
    """VS Code's own record of its windows: [last active folder, other open
    folders...] as local paths (only the paths). [] when the file is
    missing, too big or unreadable. Never writes, never raises."""
    path = path or vscode_storage_path()
    try:
        if not path or not os.path.isfile(path) or os.path.getsize(path) > STORAGE_MAX_BYTES:
            return []
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    state = data.get("windowsState") if isinstance(data, dict) else None
    if not isinstance(state, dict):
        return []
    out = []
    last = state.get("lastActiveWindow")
    windows = [last] if isinstance(last, dict) else []
    opened = state.get("openedWindows")
    if isinstance(opened, list):
        windows += [w for w in opened if isinstance(w, dict)]
    for w in windows:
        folder = _file_uri_to_path(w.get("folder") or w.get("folderUri"))
        if folder and folder not in out:
            out.append(folder)
    return out[:10]


# ============================================================
# VS CODE WINDOW TITLE
# ============================================================

_TITLE_SEPARATORS = re.compile(r"\s+[-—–]\s+")


def project_from_title(title):
    """The workspace (folder) name from VS Code's default window title
    "[file - ]<folder> - Visual Studio Code"; None for any other shape. Only
    the folder name is kept, never the file name."""
    parts = [p.strip() for p in _TITLE_SEPARATORS.split(str(title or "").strip()) if p.strip()]
    if len(parts) < 2 or "visual studio code" not in parts[-1].lower():
        return None
    name = parts[-2].lstrip("● ").strip()          # "●" unsaved marker
    name = re.sub(r"\s*\[[^\]]*\]\s*$", "", name)          # "[Administrator]", "[WSL...]"
    if len(parts) == 2 and "." in name:
        return None                    # "file.py - Visual Studio Code": no folder open
    return name[:NOTE_NAME_MAX] or None


def folder_for_project(project, folders):
    """The folder among VS Code's own records whose name is ``project``
    (None when none is: a title is never paired with another repo); with no
    project, the last active one; else None."""
    if project:
        for folder in folders:
            if os.path.basename(folder.rstrip("\\/")).lower() == project.lower():
                return folder
        return None
    return folders[0] if folders else None


# ============================================================
# READ-ONLY GIT SUMMARY
# ============================================================

def _git_exe():
    return shutil.which("git")


def _git(repo, args, timeout):
    """One read-only git call: --no-optional-locks (status never rewrites
    the index), fsmonitor off, no prompts, no shell, no window. stdout, or
    None on any failure or timeout."""
    exe = _git_exe()
    if not exe:
        return None
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            [exe, "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", repo] + list(args),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, creationflags=flags,
        )
    except Exception:
        return None
    return done.stdout if done.returncode == 0 else None


def git_summary(repo, timeout=GIT_TIMEOUT_S):
    """{"branch", "commit", "subject", "dirty"} for a local repo, or None when
    the folder or drive is gone, it is not a repo, git is missing or git
    refuses (dubious ownership on a removable drive, a corrupt repo).
    Read-only: three git reads, each with a short timeout; nothing is
    written to .git."""
    try:
        if not repo or not os.path.isdir(repo) or not os.path.exists(os.path.join(repo, ".git")):
            return None
    except Exception:
        return None
    branch = _git(repo, ["rev-parse", "--abbrev-ref", "HEAD"], timeout)
    if branch is None:
        return None
    out = {"branch": branch.strip()[:NOTE_BRANCH_MAX], "commit": "", "subject": "", "dirty": None}
    log = _git(repo, ["log", "-1", "--format=%h%x1f%s"], timeout)
    if log and "\x1f" in log:
        commit, subject = log.strip().split("\x1f", 1)
        out["commit"] = commit.strip()[:NOTE_HASH_MAX]
        out["subject"] = " ".join(subject.split())[:NOTE_SUBJECT_MAX]
    status = _git(repo, ["status", "--porcelain", "--untracked-files=normal"], timeout)
    if status is not None:
        out["dirty"] = sum(1 for line in status.splitlines() if line.strip())
    return out


# ============================================================
# WORK NOTES RECORD
# ============================================================

def notes_from_saved(raw):
    """The saved work notes as a dict ({} when none or unreadable)."""
    try:
        data = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
    except (ValueError, TypeError):
        data = {}
    return clean_notes(data) if isinstance(data, dict) else {}


def clean_notes(data):
    """Only the known fields, each capped; nothing else is ever stored."""
    caps = {"folder": NOTE_PATH_MAX, "project": NOTE_NAME_MAX, "branch": NOTE_BRANCH_MAX,
            "commit": NOTE_HASH_MAX, "subject": NOTE_SUBJECT_MAX, "updated": 32}
    out = {}
    for key, cap in caps.items():
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            out[key] = " ".join(value.split())[:cap] if key != "folder" else value.strip()[:cap]
    dirty = data.get("dirty")
    if isinstance(dirty, int) and not isinstance(dirty, bool) and 0 <= dirty < 1_000_000:
        out["dirty"] = dirty
    return out


def build_notes(previous, project=None, folders=None, git=None, now=None):
    """New notes from the latest readings: the folder VS Code recorded (the
    one named like the title's project when there is one), its project name
    and git state. A reading that is missing keeps the previous value only
    while the folder is the same."""
    prev = clean_notes(previous or {})
    folder = folder_for_project(project, folders or [])
    if not folder and (not project or project == prev.get("project")):
        folder = prev.get("folder")
    same = folder == prev.get("folder") and (not project or project == prev.get("project"))
    notes = {"folder": folder} if folder else {}
    name = project or (os.path.basename(folder.rstrip("\\/")) if folder else None)
    if name:
        notes["project"] = name
    if git:
        notes.update({k: git[k] for k in ("branch", "commit", "subject") if git.get(k)})
        if isinstance(git.get("dirty"), int):
            notes["dirty"] = git["dirty"]
    elif same:
        notes.update({k: prev[k] for k in ("branch", "commit", "subject", "dirty") if k in prev})
    if not notes:
        return prev
    notes["updated"] = (now or datetime.now()).isoformat(timespec="seconds")
    return clean_notes(notes)


# ============================================================
# RECAP TEXT
# ============================================================

def _files(n):
    return f"{n} file{'' if n == 1 else 's'}"


def recap_text(notes):
    """The on-screen recap: "Last time: <project> (<branch>). Last commit:
    <subject> (<hash>). N files uncommitted." Parts that are unknown are left
    out; "" with no project at all."""
    notes = notes or {}
    project = notes.get("project")
    if not project:
        return ""
    parts = [f"Last time: {project}" + (f" ({notes['branch']})" if notes.get("branch") else "") + "."]
    if notes.get("subject"):
        parts.append(f"Last commit: {notes['subject']}"
                     + (f" ({notes['commit']})" if notes.get("commit") else "") + ".")
    dirty = notes.get("dirty")
    if isinstance(dirty, int):
        parts.append("No uncommitted files." if dirty == 0 else f"{_files(dirty)} uncommitted.")
    return " ".join(parts)


def spoken_line(response, notes, speak_details=False):
    """What Mist says: the configured response, then "You were in
    <project>." Only with ``speak_details`` the branch, last commit and
    uncommitted count are spoken too (they are always on screen)."""
    line = _clean_line(response, RESPONSE_MAX_CHARS)
    notes = notes or {}
    project = notes.get("project")
    if not project:
        return line
    words = [line, f"You were in {project}."]
    if speak_details:
        if notes.get("branch"):
            words.append(f"On branch {notes['branch']}.")
        if notes.get("subject"):
            words.append(f"Last commit: {notes['subject']}.")
        dirty = notes.get("dirty")
        if isinstance(dirty, int):
            words.append("No uncommitted files." if dirty == 0 else f"{_files(dirty)} uncommitted.")
    return " ".join(w for w in words if w)


# ============================================================
# OPEN LIST
# ============================================================

# What the routine opens, in order (Settings > Welcome Home > Recap; at most
# OPEN_MAX_ITEMS). Kinds: "vscode" (the last VS Code project: the existing
# launch path and its focus fallbacks), "app" (a name the existing open_app
# resolver knows), "folder" (an absolute path to a directory) and "url"
# (http or https only). Each item is {"kind", "value"} ("vscode" has no
# value). Pure: shape checks only; the Api checks that a folder exists and an
# app resolves when one is added, and again when the routine runs.
OPEN_KINDS = ("vscode", "app", "folder", "url")
OPEN_MAX_ITEMS = 5
OPEN_APP_MAX_CHARS = 80
OPEN_URL_MAX_CHARS = 2000
OPEN_MAX_MESSAGE = f"The list holds at most {OPEN_MAX_ITEMS} items."
# Characters a web address never needs (spaces, quotes, angle brackets...).
_URL_BAD_CHARS = re.compile(r'[\s"<>\\^`{|}\x00-\x1f\x7f]')
_APP_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')


def default_open_items():
    """Today's behavior: the last VS Code project only."""
    return [{"kind": "vscode"}]


def url_problem(url):
    """Why ``url`` cannot be on the list, or None. http(s) with a host only."""
    text = str(url or "").strip()
    if not text:
        return "Type a web address."
    if len(text) > OPEN_URL_MAX_CHARS:
        return "That web address is too long."
    if _URL_BAD_CHARS.search(text):
        return "That web address has spaces or characters a link can't have."
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return "That isn't a web address."
    if parts.scheme.lower() not in ("http", "https"):
        return "Only web addresses starting with http:// or https:// can be added."
    if not parts.hostname:
        return "That web address has no site name."
    return None


def folder_problem(path):
    """Why ``path`` cannot be a folder item by its shape, or None (whether it
    exists is the Api's check)."""
    text = str(path or "").strip()
    if not text:
        return "Choose a folder."
    if len(text) > NOTE_PATH_MAX:
        return "That folder path is too long."
    if any(ord(c) < 32 for c in text) or not os.path.isabs(text):
        return "That isn't a full folder path."
    return None


def app_problem(name):
    """Why ``name`` cannot be an app item by its shape, or None (whether the
    resolver knows it is the Api's check)."""
    text = _clean_line(name, OPEN_APP_MAX_CHARS + 1)
    if len(re.sub(r"[^0-9a-z]", "", text.lower())) < 2:
        return "Type the app's name."
    if len(text) > OPEN_APP_MAX_CHARS:
        return "That app name is too long."
    if _APP_BAD_CHARS.search(text):
        return "Type the app's name, not a path or a command."
    return None


def clean_open_item(item):
    """(item, problem): one list item in its stored shape, or None and why."""
    if not isinstance(item, dict) or item.get("kind") not in OPEN_KINDS:
        return None, "Unknown kind of item."
    kind = item["kind"]
    if kind == "vscode":
        return {"kind": "vscode"}, None
    value = item.get("value")
    if not isinstance(value, str):
        return None, "Could not save this item."
    if kind == "app":
        problem = app_problem(value)
        value = _clean_line(value, OPEN_APP_MAX_CHARS)
    elif kind == "folder":
        problem = folder_problem(value)
        value = value.strip()
    else:
        problem = url_problem(value)
        value = value.strip()
    return (None, problem) if problem else ({"kind": kind, "value": value}, None)


def _item_key(item):
    return (item["kind"], str(item.get("value", "")).casefold())


def open_items_from_saved(raw):
    """The saved list, cleaned: bad items and repeats dropped, at most
    OPEN_MAX_ITEMS. An empty saved list stays empty (the user removed
    everything); anything that is not a list = the default."""
    if not isinstance(raw, list):
        return default_open_items()
    out, seen = [], set()
    for item in raw:
        clean, _problem = clean_open_item(item)
        if clean and _item_key(clean) not in seen:
            seen.add(_item_key(clean))
            out.append(clean)
    return out[:OPEN_MAX_ITEMS]


def add_open_item(items, item):
    """(new list, problem): ``item`` appended at the end."""
    items = open_items_from_saved(items)
    clean, problem = clean_open_item(item)
    if problem:
        return items, problem
    if len(items) >= OPEN_MAX_ITEMS:
        return items, OPEN_MAX_MESSAGE
    if any(_item_key(i) == _item_key(clean) for i in items):
        return items, "That is already on the list."
    return items + [clean], None


def reorder_open_items(current, wanted):
    """(new list, problem): ``wanted`` may only reorder or drop items already
    on ``current`` (Settings' move up/down and Remove); nothing new."""
    current = open_items_from_saved(current)
    if not isinstance(wanted, list):
        return current, "Could not save the list."
    known = {_item_key(i): i for i in current}
    out = []
    for item in wanted:
        clean, _problem = clean_open_item(item)
        if clean is None or _item_key(clean) not in known:
            return current, "Could not save the list."
        if clean not in out:
            out.append(known[_item_key(clean)])
    return out, None


def open_item_label(item):
    """A short label for Settings and the recap's failure line: "last VS Code
    project", the app name, the folder's name, the site's host."""
    kind = item.get("kind")
    value = str(item.get("value") or "")
    if kind == "vscode":
        return "last VS Code project"
    if kind == "folder":
        return os.path.basename(value.rstrip("\\/")) or value
    if kind == "url":
        try:
            host = urllib.parse.urlsplit(value).hostname or value
        except ValueError:
            host = value
        return host[4:] if host.startswith("www.") else host
    return value


# ============================================================
# WELCOME RECAP
# ============================================================

# "Recap shows:" (Settings): the work notes (recap_text), pending reminders and
# the unfinished task (the briefing's own lines, task_lines), then one
# "Couldn't open X." line per list item that failed. With only the work notes
# it is exactly the old one-line recap.
RECAP_PARTS = ("notes", "reminders", "unfinished")


def recap_parts_from_saved(raw):
    """{part: bool} for every RECAP_PARTS key; missing or bad = on."""
    raw = raw if isinstance(raw, dict) else {}
    return {k: raw[k] if isinstance(raw.get(k), bool) else True for k in RECAP_PARTS}


def failure_line(item):
    return f"Couldn't open {open_item_label(item)}."


def welcome_recap(notes, reminders, unfinished, parts, failed, now=None):
    """The on-screen recap ("" = nothing to show). ``parts``: the "Recap
    shows" choices; ``failed``: the list items that did not open."""
    parts = recap_parts_from_saved(parts)
    lines = []
    if parts["notes"]:
        line = recap_text(notes)
        if line:
            lines.append(line)
    lines += task_lines(reminders if parts["reminders"] else [],
                        unfinished if parts["unfinished"] else None, [], now or datetime.now())
    lines += [failure_line(item) for item in (failed or [])]
    return "\n".join(lines)


# ============================================================
# CLAP DETECTOR SETTINGS
# ============================================================

# A clap: one short, sharp burst. Each 10 ms frame's RMS is compared with a
# rolling noise floor; an onset needs a jump over the floor (ONSET_RATIO), a
# sharp attack over the frame before (ATTACK_RATIO) and a loud enough peak
# (MIN_PEAK_DBFS); it ends once the RMS falls below END_FRACTION of its own
# peak (about -10 dB) or near the floor. Only bursts shorter than
# MAX_CLAP_S count. A double clap: two of them GAP_MIN_S..GAP_MAX_S apart
# (onset to onset), nothing else for LEAD_QUIET_S before the first and
# TAIL_QUIET_S after the second (typing, applause and music make many
# onsets). After a detection everything is ignored for REFRACTORY_S.
FRAME_S = 0.010
MAX_CLAP_S = 0.080
GAP_MIN_S = 0.2
GAP_MAX_S = 0.9
LEAD_QUIET_S = 0.5
TAIL_QUIET_S = 0.5
REFRACTORY_S = 3.0
ATTACK_RATIO = 3.0
END_FRACTION = 0.3
FLOOR_END_RATIO = 3.0
MAX_EVENT_S = 2.0               # a longer event is closed (it is not a clap)
RESYNC_GAP_S = 0.25             # a wall-clock gap this long restarts the sample clock
CLAP_SENSITIVITY = {            # (ONSET_RATIO over the floor, MIN_PEAK_DBFS)
    "low": (10.0, -14.0),
    "medium": (6.0, -20.0),
    "high": (4.0, -26.0),
}


# ============================================================
# CLAP DETECTOR
# ============================================================

class ClapDetector:
    """Double-clap detector over raw PCM chunks. feed() returns a dict
    {"peak_db", "gap"} on a double clap, else None. Keeps only numbers (a
    noise floor, two timestamps); no audio is stored."""

    def __init__(self, sensitivity="medium"):
        import audioop

        self._rms, self._max = audioop.rms, audioop.max
        self.sensitivity = sensitivity if sensitivity in CLAP_SENSITIVITY else "medium"
        self.onset_ratio, self.min_peak_db = CLAP_SENSITIVITY[self.sensitivity]
        self.clap_events = 0           # short events seen (for "claps only" clips)
        self.other_events = 0          # longer events (speech, music...)
        self.reset()

    def reset(self):
        self._floor = None
        self._prev = 0.0
        self._event = None             # {"t0", "peak_rms", "peak", "last_loud"}
        self._first = None             # (onset time, peak dB) of an armed first clap
        self._candidate = None         # (deadline, gap, peak dB): waiting for a quiet tail
        self._last_end = -1e9
        self._refractory_until = -1e9
        self._rest = b""
        self._t = 0.0

    # -- one frame ---------------------------------------------------------

    def _floor_update(self, r):
        if self._floor is None:
            self._floor = max(r, 1.0)
        elif r < self._floor:
            self._floor += (r - self._floor) * 0.3      # quiet comes back fast
        else:
            self._floor += (r - self._floor) * 0.005    # noise rises slowly (~2 s)
        self._floor = max(self._floor, 1.0)

    def _close_event(self, t_end, full):
        ev, self._event = self._event, None
        duration = ev["last_loud"] + FRAME_S - ev["t0"]
        peak_db = 20.0 * math.log10(max(ev["peak"], 1) / full)
        is_clap = duration <= MAX_CLAP_S + 1e-9 and peak_db >= self.min_peak_db
        if is_clap:
            self.clap_events += 1
        else:
            self.other_events += 1
        t0 = ev["t0"]
        if t0 < self._refractory_until:
            self._last_end = t_end
            return
        if self._candidate is not None or not is_clap:
            self._candidate = None      # something else in the tail, or not a clap
            self._first = None
        elif self._first is not None and GAP_MIN_S <= t0 - self._first[0] <= GAP_MAX_S:
            self._candidate = (t_end + TAIL_QUIET_S, t0 - self._first[0],
                               max(peak_db, self._first[1]))
            self._first = None
        elif t0 - self._last_end >= LEAD_QUIET_S:
            self._first = (t0, peak_db)
        else:
            self._first = None          # part of a burst (typing, applause)
        self._last_end = t_end

    def _frame(self, buf, width, t, full):
        r = float(self._rms(buf, width))
        hit = None
        if self._event is None:
            floor = self._floor if self._floor is not None else r
            if (t >= self._refractory_until and r > floor * self.onset_ratio
                    and r > self._prev * ATTACK_RATIO):
                self._event = {"t0": t, "peak_rms": r, "peak": self._max(buf, width),
                               "last_loud": t}
            else:
                self._floor_update(r)
                if self._candidate is not None and t >= self._candidate[0]:
                    _deadline, gap, peak_db = self._candidate
                    self._candidate = None
                    self._first = None
                    self._refractory_until = t + REFRACTORY_S
                    hit = {"peak_db": round(peak_db, 1), "gap": round(gap, 2)}
        else:
            ev = self._event
            ev["peak_rms"] = max(ev["peak_rms"], r)
            ev["peak"] = max(ev["peak"], self._max(buf, width))
            end = max(ev["peak_rms"] * END_FRACTION, (self._floor or 1.0) * FLOOR_END_RATIO)
            if r >= end:
                ev["last_loud"] = t
            if r < end or t - ev["t0"] > MAX_EVENT_S:
                self._close_event(t, full)
        self._prev = r
        return hit

    # -- a chunk -----------------------------------------------------------

    def feed(self, chunk, sample_width, sample_rate, now=None):
        """Process one chunk (any size; a partial frame is carried over).
        ``now`` = the time the chunk ended (time.monotonic()); without it the
        detector counts time from the samples. Returns the detection or None."""
        if not chunk or sample_width not in (1, 2, 3, 4) or not sample_rate:
            return None
        frame_bytes = max(1, int(sample_rate * FRAME_S)) * sample_width
        data = self._rest + bytes(chunk)
        n = len(data) // frame_bytes
        self._rest = data[n * frame_bytes:]
        # Time comes from the samples (exact even when chunks arrive in a
        # burst); ``now`` only re-anchors it after a real gap (the stream was
        # closed while Mist spoke or another listen had the mic).
        t_end = self._t + len(chunk) / float(sample_rate * sample_width)
        if now is not None and now - t_end > RESYNC_GAP_S:
            t_end = now
            self._event = None
            self._rest = b""
        self._t = t_end
        full = float(2 ** (8 * sample_width - 1))
        hit = None
        for k in range(n):
            t = t_end - (n - k) * FRAME_S
            found = self._frame(data[k * frame_bytes:(k + 1) * frame_bytes], sample_width, t, full)
            hit = hit or found
        return hit


# ============================================================
# CLAP TAP STREAM
# ============================================================

class ClapTap:
    """A pass-through wrapper on the wake loop's OWN microphone stream (the
    _StoppableStream pattern): read() returns each chunk unchanged and feeds
    a copy's numbers to the detector. After a double clap the stream ends
    (b"") so the listen returns at once. No second stream, no audio kept,
    nothing sent anywhere."""

    def __init__(self, stream, detector, sample_width, sample_rate, meter=None,
                 clock=time.monotonic):
        self._stream, self._det = stream, detector
        self._width, self._rate = sample_width, sample_rate
        self._meter, self._clock = meter, clock
        self.fired = None                # the detection dict, once heard
        self._claps0 = detector.clap_events
        self._other0 = detector.other_events

    def read(self, size):
        if self.fired:
            return b""
        buf = self._stream.read(size)
        if buf:
            t0 = time.perf_counter()
            try:
                hit = self._det.feed(buf, self._width, self._rate, now=self._clock())
            except Exception:
                hit = None
            if self._meter is not None:
                self._meter.add(time.perf_counter() - t0)
            if hit:
                self.fired = hit
        return buf

    def only_claps(self):
        """True when every sound event in this listen was a short clap-like
        burst (no speech): such a clip has nothing to transcribe."""
        return (self._det.clap_events > self._claps0
                and self._det.other_events == self._other0)

    def close(self):
        return self._stream.close()


# ============================================================
# CLAP COST METER
# ============================================================

class CostMeter:
    """Average detector time per chunk, logged as numbers only: first after
    FIRST_REPORT chunks, then every EVERY chunks (about a minute at 44.1 kHz)."""

    FIRST_REPORT = 500
    EVERY = 3000

    def __init__(self):
        self.count = 0
        self.total = 0.0
        self._next = self.FIRST_REPORT

    def add(self, seconds):
        self.count += 1
        self.total += seconds
        if self.count >= self._next:
            self._next = self.count + self.EVERY
            print(f"[Clap] cost: avg {self.average_ms():.3f} ms per chunk over {self.count} chunks")

    def average_ms(self):
        return (self.total / self.count * 1000.0) if self.count else 0.0


# ============================================================
# INPUT CLIPPING WATCH
# ============================================================

# A mic that hits full scale on claps and clips distorts both (the clap
# detector and speech-to-text see a flat top). Peaks come from a detected
# clap and from each listen's clip, as dBFS numbers only (no audio is kept).
# Clipping = CLIP_REPEAT of the last CLIP_WINDOW peaks at full scale
# (within CLIP_DBFS of 0 dBFS); it ends when fewer remain. Pure.
CLIP_DBFS = -0.1
CLIP_WINDOW = 10
CLIP_REPEAT = 3
CLIP_HINT = "Input is clipping, move the mic away or lower input volume."
# The chat's one-time note when clipping starts (shown once per session,
# never spoken; the Settings hint above stays).
CLIP_CHAT_NOTE = ("Your microphone is too loud, so speech recognition may suffer. "
                  "Lower the input volume in Windows: Settings > System > Sound > Input.")


def peak_dbfs(peak, sample_width=2):
    """A sample peak (audioop.max) as dBFS; None when unknown."""
    try:
        full = float(2 ** (8 * int(sample_width) - 1))
        return 20.0 * math.log10(max(float(peak), 1.0) / full)
    except (TypeError, ValueError):
        return None


class ClipWatch:
    """note(peak_db, source) -> "on" | "off" | "" (the clipping state
    changed); ``clipping`` and counts for the log and Settings. Thread-safe."""

    def __init__(self, window=CLIP_WINDOW, repeat=CLIP_REPEAT, limit_db=CLIP_DBFS):
        self.window, self.repeat, self.limit_db = window, repeat, limit_db
        self.recent = []                # 1/0 per peak, newest last
        self.clipped = {}               # source -> clipped peaks this session
        self.clipping = False
        self._lock = threading.Lock()

    def note(self, peak_db, source="clip"):
        if peak_db is None:
            return ""
        with self._lock:
            hit = peak_db >= self.limit_db
            if hit:
                self.clipped[source] = self.clipped.get(source, 0) + 1
            self.recent = (self.recent + [1 if hit else 0])[-self.window:]
            now = sum(self.recent) >= self.repeat
            if now == self.clipping:
                return ""
            self.clipping = now
            return "on" if now else "off"

    def counts(self):
        """(full-scale peaks in the recent window, peaks in it, per-source
        session counts)."""
        with self._lock:
            return sum(self.recent), len(self.recent), dict(self.clipped)


# ============================================================
# TRIGGER GATE
# ============================================================

# One gate for every trigger source (typed, push-to-talk, the wake loop's
# phrase, a double clap), so "clap, then say the phrase" is ONE run. Pure:
# the caller passes the clock and logs. Times are time.monotonic() seconds;
# ``at`` is when the trigger was heard (a phrase clip's end, so a slow
# transcription still counts from when it was said), ``now`` the decision time.
MERGE_S = 45.0          # after a run starts, any trigger heard this soon joins it
COMBO_S = 6.0           # "Require clap AND phrase": the most apart the two may be
# A clap still alone is given up this long after its window ends, so a phrase
# said inside the window but transcribed late (judged by its clip end) still
# joins it.
COMBO_EXPIRE_GRACE_S = 3.0


class TriggerGate:
    """decide(kind, at, now, combo) -> (decision, seconds, token):
    "merged" (a run started under MERGE_S before ``at``; seconds = since that
    start), "run" (start the routine; seconds = clap-phrase gap in combo mode,
    else None; token for cancel()), or "waiting" (combo mode: this half was
    noted, the other half is needed within COMBO_S, either order). ``kind`` is
    "clap" or "phrase". Thread-safe."""

    def __init__(self, merge_s=MERGE_S, combo_s=COMBO_S):
        self.merge_s, self.combo_s = merge_s, combo_s
        self.run_at = None              # when the last run started
        self.pending = None             # combo mode: (kind, at) of the first half
        self._lock = threading.Lock()

    def decide(self, kind, at, now, combo=False):
        with self._lock:
            if self.run_at is not None and at - self.run_at < self.merge_s:
                return "merged", max(0.0, now - self.run_at), None
            gap = None
            if combo:
                p = self.pending
                if not (p and p[0] != kind and abs(at - p[1]) <= self.combo_s):
                    self.pending = (kind, at)
                    return "waiting", None, None
                gap = abs(at - p[1])
            self.pending = None
            self.run_at = now
            return "run", gap, now

    def expire(self, kind, at):
        """Combo mode: the half noted at ``at`` is still alone after its
        window. True (and it is forgotten) only when it is still the pending
        half: a run, or a newer half of the same kind, already replaced it."""
        with self._lock:
            if self.pending == (kind, at):
                self.pending = None
                return True
            return False

    def extend(self, kind, at, now):
        """Combo mode: the half noted at ``at`` waits a whole new window from
        ``now``. False when it is not the pending half any more."""
        with self._lock:
            if self.pending != (kind, at):
                return False
            self.pending = (kind, now)
            return True

    def cancel(self, token):
        """A run that was claimed but could not start (a task or a voice turn
        was busy) does not hold the window."""
        with self._lock:
            if token is not None and self.run_at == token:
                self.run_at = None


# ============================================================
# BRIEFING TEXT
# ============================================================

# Settings > Assistant "Briefing at first launch" (row BRIEFING_KEY, default
# off; Api.maybe_brief): up to four short lines built on this PC from what is
# already stored (pending reminders, the unfinished task kept for "continue",
# paused tasks, the Welcome home work notes). Pure: no model call, no network.
# Shown once a day (row BRIEFING_DATE_KEY); spoken per speech level
# (briefing_spoken). Separate from Welcome home, which wins when both would
# show within MERGE_S.
BRIEFING_KEY = "briefing"
BRIEFING_DATE_KEY = "last_briefing_date"
BRIEFING_ITEM_CHARS = 60
BRIEFING_REMINDERS_SHOWN = 3
BRIEFING_PAUSED_SHOWN = 3
BRIEFING_GOAL_CHARS = 80
_COUNT_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                "ten")


def _brief_cut(text, n=BRIEFING_ITEM_CHARS):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 3].rstrip() + "..."


def _count(n, one, many):
    word = _COUNT_WORDS[n] if 0 <= n < len(_COUNT_WORDS) else str(n)
    return f"{word} {one if n == 1 else many}"


def _age_label(at, now):
    """'from earlier today' / 'from yesterday' / 'from N hours ago'."""
    try:
        then = datetime.fromtimestamp(float(at))
    except Exception:
        return "from earlier"
    days = (now.date() - then.date()).days
    if days <= 0:
        return "from earlier today"
    if days == 1:
        return "from yesterday"
    return f"from {max(1, int((now - then).total_seconds() // 3600))} hours ago"


def briefing_lines(notes, reminders, unfinished, paused_tasks, now):
    """The briefing's lines (at most four; [] = nothing to show).
    ``reminders``: texts; ``unfinished``: {goal, at (epoch seconds)} or None;
    ``paused_tasks``: names; ``now``: a datetime."""
    lines = task_lines(reminders, unfinished, paused_tasks, now)
    recap = recap_text(notes)
    if recap:
        lines.append(recap)
    return lines[:4]


# ------------------------------------------------------------
# BRIEFING: REMINDER, UNFINISHED AND PAUSED LINES
# ------------------------------------------------------------

def task_lines(reminders, unfinished, paused_tasks, now):
    """The reminders / unfinished task / paused tasks lines, shared by the
    briefing and Welcome home's recap (welcome_recap)."""
    lines = []
    texts = [_brief_cut(t) for t in (reminders or []) if str(t or "").strip()]
    if texts:
        shown = "; ".join(texts[:BRIEFING_REMINDERS_SHOWN])
        more = len(texts) - BRIEFING_REMINDERS_SHOWN
        lines.append(f"Reminders ({len(texts)}): {shown}" + (f"; and {more} more." if more > 0
                                                              else "."))
    if isinstance(unfinished, dict) and str(unfinished.get("goal") or "").strip():
        goal = str(unfinished["goal"]).split("\n\n[", 1)[0]      # never the progress mark
        lines.append(f"Unfinished task {_age_label(unfinished.get('at'), now)}: "
                     f"{_brief_cut(goal, BRIEFING_GOAL_CHARS)}. Say \"continue\".")
    names = [_brief_cut(n, 40) for n in (paused_tasks or []) if str(n or "").strip()]
    if names:
        lines.append("Paused: " + ", ".join(f"say \"resume {n}\""
                                            for n in names[:BRIEFING_PAUSED_SHOWN]) + ".")
    return lines


def briefing_text(notes, reminders, unfinished, paused_tasks, now):
    """The on-screen briefing ("" = nothing to show)."""
    return "\n".join(briefing_lines(notes, reminders, unfinished, paused_tasks, now))


def briefing_count_sentence(reminders, unfinished, paused_tasks):
    """Brief speech: one count sentence ("Two reminders and one unfinished
    task."), "" when there is nothing to count."""
    parts = []
    n = len([t for t in (reminders or []) if str(t or "").strip()])
    if n:
        parts.append(_count(n, "reminder", "reminders"))
    if isinstance(unfinished, dict) and unfinished.get("goal"):
        parts.append("one unfinished task")
    p = len([t for t in (paused_tasks or []) if str(t or "").strip()])
    if p:
        parts.append(_count(p, "paused task", "paused tasks"))
    if not parts:
        return ""
    text = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return text[0].upper() + text[1:] + "."


def briefing_spoken(lines, count_sentence, level):
    """What the briefing says at a speech level: quiet nothing, brief the
    count sentence (else the first line), normal/full the lines (the speech
    budget then applies)."""
    if level == "quiet" or not lines:
        return ""
    if level == "brief":
        return count_sentence or lines[0]
    return " ".join(lines)
