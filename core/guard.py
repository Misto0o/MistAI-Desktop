# ============================================================
# DESTRUCTIVE-ACTION GUARD MODULE
# ============================================================
#
# One check, run by Executor.run right before an action's input is sent:
# would this delete, erase or overwrite something? It reads the window in
# front, its dialog text and buttons and the focused control (UIA), and the
# action's own target (a numbered control's name, a click's text, a
# command's paths). A held action asks through the existing confirmation
# flow; a protected location asks a second time naming the path; nobody to
# ask (unattended, no prompt) refuses. A refused action sends nothing.
#
# SECTION INDEX
#   1. WORDING
#   2. UI CONTEXT
#   3. DECISION
#   4. PROTECTED LOCATIONS
#   5. PATHS IN A COMMAND OR PARAMETER
#   6. STATEMENTS AND THE FOLDER EACH RUNS IN
#   7. CLASSIFY: UI INPUT
#   8. CLASSIFY: FILES AND COMMANDS
#   9. CLASSIFY
#   10. READING THE UI (REAL DESKTOP)
#   11. GATE
# ============================================================

"""
core/guard.py — destructive-action guard (see docs/ARCHITECTURE.md "Destructive guard").

Pure classification (classify) is separate from the OS probe
(read_ui_context) so tests feed it fake contexts.
"""

import fnmatch
import inspect
import os
import re
import string
import threading
import time
from dataclasses import dataclass, field

from .config import (
    PROTECTED_KNOWN_FOLDERS, PROTECTED_NAME_PREFIXES, RISKY_CONTROL_RX, SAFE_CONTROL_RX,
    confirm_card, hide_outgoing_secrets, set_confirm_card,
    extra_protected_paths, is_risky_control, is_safe_control, memory_db_path,
    risky_control_effect, sensitive_field_kind, sensitive_field_refusal, unattended_mode,
)
from .tools import reason_id
from .tools import (GIT_DESTRUCTIVE_RX, _outside_quotes, command_is_mutating,
                    command_read_only_tier, command_start_folder, command_timeout,
                    normalize_chord)


# ============================================================
# WORDING
# ============================================================
# Control names that delete/erase/overwrite when activated, and dialog text
# that asks to. Plain "Clear" (Calculator's C key), "Format" (a menu), or
# "Replace" (find and replace) are not destructive alone.

# Control names: the ONE shared risky-control list (config RISKY CONTROLS),
# also used by the agent's confirmation gate (tools.is_destructive).
DESTRUCTIVE_NAME_RX = RISKY_CONTROL_RX
DESTRUCTIVE_TEXT_RX = re.compile(
    r"\b(?:delete|deleting|deletion|remove|removing|erase|erasing|uninstall|wipe|wiping"
    r"|permanently|and\s+(?:all\s+)?its\s+contents|recycle\s*bin|move\s+to\s+(?:the\s+)?trash"
    r"|cannot\s+be\s+undone|can'?t\s+be\s+undone|irreversible|overwrite|discard"
    r"|replace\s+the\s+files?|format(?:ting)?\s+(?:the\s+|this\s+)?(?:disk|drive|volume|partition)"
    r"|all\s+data\s+on)\b",
    re.IGNORECASE,
)
# Buttons that back out: never held, even on a delete dialog (shared list).
SAFE_NAME_RX = SAFE_CONTROL_RX
VERBS = ("delete", "remove", "erase", "uninstall", "discard", "overwrite", "replace",
         "format", "empty", "wipe", "reset", "clear", "move")

# UIA control types: a file/list/tree item (Delete there deletes files) vs a
# text field or document (Delete there edits text).
ITEM_TYPES = frozenset({"ListItem", "TreeItem", "DataItem", "List", "Tree", "DataGrid", "Table"})
TEXT_TYPES = frozenset({"Edit", "Document", "ComboBox"})
BUTTON_TYPES = frozenset({"Button", "SplitButton", "MenuItem", "Hyperlink"})

UI_INPUT_ACTIONS = ("type_text", "type_search", "press_key", "hotkey",
                    "uia_click", "click_on_text", "click_nth", "click_coords")
KEY_ACTIONS = ("type_text", "type_search", "press_key", "hotkey")
# The two actions whose parameter is the key or chord that gets pressed.
KEY_PRESS_ACTIONS = ("press_key", "hotkey")
# The user's own Firefox window (MistAI types no password into a web page).
BROWSER_WINDOW_CLASSES = ("MozillaWindowClass",)
FILE_WRITE_ACTIONS = ("write_file", "patch_json", "patch_file", "save_file_as")
# Keys that only move focus or back out: never held on a dialog.
NAV_KEYS = frozenset({"escape", "esc", "tab", "up", "down", "left", "right", "home", "end",
                      "pageup", "pagedown", "pgup", "pgdn", "shift", "ctrl", "alt"})
ACTIVATE_KEYS = frozenset({"enter", "return", "space"})
DELETE_KEYS = frozenset({"delete", "del"})


def is_destructive_name(name):
    """A risky control name (config.is_risky_control: delete, send, buy, submit)."""
    return is_risky_control(name)


def is_safe_name(name):
    return is_safe_control(name)


def destructive_sentence(text):
    """The sentence of ``text`` that asks to delete/erase/overwrite, else ""."""
    for part in re.split(r"(?<=[.?!])\s+|\n+", " ".join(str(text or "").split("\n"))):
        if DESTRUCTIVE_TEXT_RX.search(part):
            return " ".join(part.split())[:160]
    return ""


def quoted_names(text):
    """Names in quotes in ``text`` ('Mist.AI', "notes.txt", 'x')."""
    return [a or b or c for a, b, c in
            re.findall(r"'([^'\n]{1,120})'|\"([^\"\n]{1,120})\"|[‘“]([^’”\n]{1,120})[’”]",
                       str(text or ""))]


def plain_what(sentence, fallback_name=""):
    """A short plain description: "delete 'Mist.AI' and its contents"."""
    s = str(sentence or "")
    low = s.lower()
    verb = next((v for v in VERBS if re.search(rf"\b{v}", low)), "delete")
    if "recycle" in low and verb == "move":
        verb = "delete"
    names = quoted_names(s) or ([fallback_name] if fallback_name else [])
    what = f"{'permanently ' if 'permanently' in low else ''}{verb}"
    if names:
        what += f" '{names[0]}'"
    if "contents" in low:
        what += " and its contents"
    elif not names and s:
        what = s.rstrip("?.! ")[:120]
    return what


# ============================================================
# UI CONTEXT
# ============================================================

@dataclass
class UIContext:
    """What the guard knows about the window in front. known=False: nothing
    could be read (every UI rule then needs other evidence)."""
    known: bool = False
    hwnd: int = 0
    title: str = ""
    cls: str = ""
    is_dialog: bool = False
    dialog_text: str = ""            # title + text and button names of a dialog
    buttons: tuple = ()               # button names of a dialog
    focus_type: str = ""              # UIA control type of the focused element
    focus_name: str = ""
    focus_password: bool = False
    never_read: bool = False          # a never-read app's window (names stay local)
    # MistAI's own browser in front: the focused web field's attributes
    # (type, autocomplete, name, id, label, placeholder, aria), else {}.
    web_field: dict = field(default_factory=dict)

    @property
    def dialog_destructive(self):
        """The dialog's own text asks to delete/erase/overwrite (button names
        are not counted: a "Don't save" button does not make Save destructive)."""
        lines = self.dialog_text.splitlines()
        text = " ".join(t for t in lines if t.strip() not in self.buttons)
        return self.is_dialog and bool(DESTRUCTIVE_TEXT_RX.search(text))

    @property
    def destructive_buttons(self):
        return [b for b in self.buttons if is_destructive_name(b)] if self.is_dialog else []

    @property
    def focus_is_item(self):
        return self.focus_type in ITEM_TYPES

    @property
    def focus_is_text(self):
        return self.focus_type in TEXT_TYPES


# ============================================================
# DECISION
# ============================================================

@dataclass
class Decision:
    verdict: str = "allow"           # allow | confirm | refuse
    reason: str = ""                 # fixed label (console, audit)
    what: str = ""                   # plain: "delete 'Mist.AI' and its contents"
    question: str = ""               # the confirmation question
    refusal: str = ""                # model-facing text when refused outright
    protected: str = ""              # the protected location involved
    window: str = ""                 # for the audit
    control: str = ""
    password: bool = False           # typing goes into a password field (audit: length only)
    warning: str = ""                # a sentence shown above run_command's card

    @property
    def held(self):
        return self.verdict != "allow"


def _confirm(reason, what, ctx=None, control="", question=""):
    what = str(what or "").strip()
    q = question or (what[:1].upper() + what[1:] + "?" if what else "Allow this action?")
    return Decision("confirm", reason, what, q, window=getattr(ctx, "title", "") or "",
                    control=control)


def blocked_text(decision, why="the user did not approve it"):
    """The model's observation for a held action that did not run."""
    if decision.refusal:
        return decision.refusal
    what = decision.what or "delete or overwrite something"
    extra = (f" {decision.protected} is a protected location." if decision.protected else "")
    return (f"BLOCKED: this would {what}; {why}. Nothing was sent or changed.{extra} "
            "Ask the user (ask_user) or stop; do not try another way to do the same thing.")


# ============================================================
# PROTECTED LOCATIONS
# ============================================================
# (path, kind): "tree" = the folder and everything in it; "root" = the
# folder itself and anything above it (not files inside it). Built at call
# time, cached for PROTECTED_CACHE_S (the workspace root is added per call).

PROTECTED_CACHE_S = 30.0
_cache = {"at": -1e9, "entries": ()}


def _norm(path):
    try:
        p = os.path.abspath(os.path.expandvars(os.path.expanduser(str(path).strip().strip('"\''))))
    except Exception:
        return ""
    if re.fullmatch(r"[A-Za-z]:", p):
        p += "\\"
    p = os.path.normcase(p)
    return p if re.fullmatch(r"[a-z]:\\", p) else p.rstrip("\\/")


def _letters(name):
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def repo_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# Title: MistAI's own folders (the source folder, and the program folder when built)
def own_folders():
    """The folders MistAI itself lives in: its source folder and, in a built
    app, the folder of MistAI.exe."""
    import sys

    out = [repo_root()]
    if getattr(sys, "frozen", False):
        out.append(os.path.dirname(os.path.abspath(sys.executable)))
    return out


# Title: the own folder a path is in (as the user would write it), or ""
def own_folder_hit(path):
    n = _norm(path)
    if not n:
        return ""
    for own in own_folders():
        o = _norm(own)
        if o and (n == o or n.startswith(o.rstrip("\\") + "\\")):
            return os.path.abspath(own)
    return ""


def _drive_roots():
    try:
        import ctypes

        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase) if mask >> i & 1]
    except Exception:
        return []


def _shell_folders():
    out = []
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
            for name in PROTECTED_KNOWN_FOLDERS:
                try:
                    out.append(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    pass
    except Exception:
        pass
    home = os.path.expanduser("~")
    out += [os.path.join(home, d) for d in ("Desktop", "Documents", "Downloads", "Pictures",
                                            "Music", "Videos")]
    out += [os.environ[v] for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
            if os.environ.get(v)]
    return out


def _mistai_siblings(root):
    parent = os.path.dirname(root)
    try:
        names = os.listdir(parent)
    except OSError:
        return []
    return [os.path.join(parent, n) for n in names
            if any(_letters(n).startswith(p) for p in PROTECTED_NAME_PREFIXES)]


def static_protected_entries():
    trees = [*own_folders(), *_mistai_siblings(repo_root()),
             os.path.dirname(os.path.join(os.path.expanduser("~"), "MistAI", "x")),
             *extra_protected_paths()]
    db_dir = os.path.dirname(memory_db_path())
    if os.path.basename(db_dir).lower() == "mistai":
        trees.append(db_dir)
    roots = [os.path.expanduser("~"), *_drive_roots(), *_shell_folders(), os.getcwd()]
    out, seen = [], set()
    for kind, paths in (("tree", trees), ("root", roots)):
        for p in paths:
            n = _norm(p)
            if n and n not in seen:
                seen.add(n)
                _DISPLAY[n] = os.path.abspath(os.path.expandvars(os.path.expanduser(str(p))))
                out.append((n, kind))
    return tuple(out)


_DISPLAY = {}


def display(entry):
    """A protected entry as the user would write it (its original case)."""
    return _DISPLAY.get(entry, entry)


def protected_entries(api=None):
    now = time.monotonic()
    if now - _cache["at"] > PROTECTED_CACHE_S:
        _cache["entries"], _cache["at"] = static_protected_entries(), now
    entries = list(_cache["entries"])
    root = getattr(getattr(api, "workspace", None), "project_root", None)
    if root and isinstance(root, str):
        n = _norm(root)
        if n and all(n != e for e, _ in entries):
            entries.append((n, "root"))
    return entries


def protected_hit(path, entries, deleting=True):
    """The protected entry ``path`` touches, else "". Inside a tree always
    counts; the entry itself or an ancestor of one counts when deleting
    (or moving) -- a write next to a root does not."""
    raw = str(path or "").strip().strip('"\'')
    if not raw:
        return ""
    if any(ch in raw for ch in "*?"):
        return _wildcard_hit(raw, entries, deleting)
    n = _norm(raw)
    if not n:
        return ""
    for e, kind in entries:
        if kind == "tree" and (n == e or n.startswith(e.rstrip("\\") + "\\")):
            return e
    if deleting:
        for e, _kind in entries:
            if n == e:
                return e
        for e, _kind in entries:
            if e.startswith(n.rstrip("\\") + "\\"):
                return e
    return ""


def _wildcard_hit(raw, entries, deleting):
    parts = re.split(r"[\\/]", raw)
    i = next(k for k, p in enumerate(parts) if "*" in p or "?" in p)
    base = _norm("\\".join(parts[:i]) or ".") if i else _norm(".")
    pattern = parts[i].lower()
    inside = protected_hit(base, [(e, k) for e, k in entries if k == "tree"], deleting=False)
    if inside:
        return inside
    if not deleting:
        return ""
    prefix = base.rstrip("\\") + "\\"
    for e, _kind in entries:
        if e.startswith(prefix):
            first = e[len(prefix):].split("\\")[0]
            if fnmatch.fnmatch(first, pattern):
                return e
    return ""


def protected_name_hit(name, entries):
    """A protected entry whose folder name is ``name`` (a dialog's quoted
    name, a selected item), else "". Drive roots have no name."""
    key = os.path.normcase(str(name or "").strip().rstrip("\\/"))
    if not key:
        return ""
    for e, _kind in entries:
        if not re.fullmatch(r"[a-z]:\\", e) and os.path.basename(e) == key:
            return e
    return ""


def protected_in_text(text, entries):
    """A protected entry named in ``text`` by full path or quoted name."""
    low = os.path.normcase(str(text or ""))
    for e, kind in entries:
        if kind == "tree" and e in low:
            return e                       # anything inside a tree
        if kind == "root" and re.search(re.escape(e.rstrip("\\")) + r"\\?(?![\\\w])", low):
            return e                       # the root itself, not a path inside it
    for name in quoted_names(text):
        hit = protected_hit(name, entries) if re.match(r"[A-Za-z]:[\\/]|\\\\", name) else \
            protected_name_hit(name, entries)
        if hit:
            return hit
    return ""


# ============================================================
# PATHS IN A COMMAND OR PARAMETER
# ============================================================
# Path-like arguments of a shell command: quoted strings and tokens with a
# drive, separator, ~, $env:/$HOME or %VAR%; a bare name only when it exists
# in the working directory. Flags (-Recurse, /s) are skipped.

_TOKEN_RX = re.compile(r'"([^"]*)"|\'([^\']*)\'|([^\s;|&(){},]+)')
_DELETE_VERB_RX = re.compile(
    r"(?<![\w-])(?:remove-item|ri|rd|rmdir|del|erase|rm|clear-content|clc|clear-recyclebin"
    r"|format|format-volume|clear-disk|initialize-disk|move-item|mi|move|mv|remove-[a-z]+"
    r"|clear-item|sdelete|sdelete64|cipher|rmtree|unlink|rmsync)(?![\w-])"
    r"|robocopy[^;|&]*/(?:mir|purge)\b",
    re.IGNORECASE,
)


def _expand(token):
    t = token
    t = re.sub(r"(?i)\$env:(\w+)", lambda m: os.environ.get(m.group(1), m.group(0)), t)
    t = re.sub(r"(?i)\$home\b", lambda m: os.path.expanduser("~"), t)
    return os.path.expandvars(os.path.expanduser(t))


_ABS_PATH_RX = re.compile(r"[A-Za-z]:|\\\\")


# Title: the path-like tokens of a command, expanded, with whether each looks like a path
def _path_tokens(command):
    """(expanded token, looks like a path) for each argument that could be a
    path; flags, /switches and URLs are skipped."""
    for a, b, c in _TOKEN_RX.findall(str(command or "")):
        tok = a or b or c
        if (not tok or tok.startswith("-") or re.fullmatch(r"/[A-Za-z?]{1,10}(?::\S*)?", tok)
                or re.match(r"[A-Za-z][\w+.-]*://", tok)):
            continue
        t = _expand(tok)
        pathish = bool(re.match(r"[A-Za-z]:|\\\\|~|\.{1,2}[\\/]|\.{1,2}$", t)) or "\\" in t or "/" in t \
            or any(ch in t for ch in "*?")
        yield t, pathish


def command_paths(command, cwd=None):
    """The command's path arguments, relative ones joined to ``cwd`` (the
    folder it runs in; this process's folder when not given)."""
    cwd = cwd or os.getcwd()
    out = []
    for t, pathish in _path_tokens(command):
        if not pathish:
            if not os.path.exists(os.path.join(cwd, t)):
                continue
        if not _ABS_PATH_RX.match(t):
            t = os.path.join(cwd, t)
        out.append(t)
    return out


# ============================================================
# STATEMENTS AND THE FOLDER EACH RUNS IN
# ============================================================
# A command is split into statements at ; && || and line breaks outside
# quotes. The start folder carries from statement to statement; cd, chdir,
# sl, Set-Location, pushd and Push-Location with a literal path change it
# (Pop-Location / popd go back). A folder change that cannot be worked out
# (a variable, a sub-expression, "cd -", a non-file drive, a change inside a
# pipeline or script block) makes the folder unknown (None) from there on.

_CD_VERBS = frozenset({"cd", "chdir", "sl", "set-location", "pushd", "push-location"})
_PUSH_VERBS = frozenset({"pushd", "push-location"})
_POP_VERBS = frozenset({"popd", "pop-location"})
_CD_VALUE_PARAMS = frozenset({"-stackname"})


# Title: split a command into statements at ; && || and line breaks outside quotes
def command_statements(command):
    text = str(command or "")
    masked = _outside_quotes(text)
    out, start, i = [], 0, 0
    while i < len(masked):
        if masked[i:i + 2] in ("&&", "||"):
            out.append(text[start:i])
            i += 2
            start = i
            continue
        if masked[i] in ";\r\n":
            out.append(text[start:i])
            start = i + 1
        i += 1
    out.append(text[start:])
    return [s.strip() for s in out if s.strip()]


# Title: the folder a cd-style statement moves to (None when it cannot be worked out)
def _cd_resolve(args, cur):
    skip_next, target = False, ""
    for a in args:
        if skip_next:
            skip_next = False
            continue
        if a.lower() in _CD_VALUE_PARAMS:
            skip_next = True
            continue
        if a.startswith("-") and a != "-":
            continue
        target = a
        break
    if not target:
        return cur                      # PowerShell 5.1: a bare cd stays put
    if target == "-" or re.search(r"[$(`*?{]", target):
        return None
    t = _expand(target)
    if re.search(r"[$(`]", t) or re.match(r"[A-Za-z][A-Za-z0-9_]+:", t):
        return None                     # a variable left, or Env:, HKLM: and the like
    if re.fullmatch(r"[A-Za-z]:", t):
        return None                     # drive-relative: that drive's own current folder
    if _ABS_PATH_RX.match(t):
        return os.path.normpath(t)
    if cur is None:
        return None
    return os.path.normpath(os.path.join(cur, t))


# Title: each statement of a command with the folder it runs in
def statement_folders(command, start):
    """[(statement, folder or None when unknown, is a folder change)]."""
    cur, stack, out = start, [], []
    for stmt in command_statements(command):
        found = _TOKEN_RX.findall(stmt)
        toks = [a or b or c for a, b, c in found]
        verb = toks[0].lower() if toks else ""
        if verb in _CD_VERBS:
            out.append((stmt, cur, True))
            if verb in _PUSH_VERBS:
                stack.append(cur)
            if re.search(r"[|(){}`]", _outside_quotes(stmt)):
                cur = None               # a pipeline, sub-expression or script block
            else:
                cur = _cd_resolve(toks[1:], cur)
            continue
        if verb in _POP_VERBS:
            out.append((stmt, cur, True))
            cur = stack.pop() if stack else None
            continue
        out.append((stmt, cur, False))
        # A folder change later in this statement (a pipeline or script block).
        bare = [c.lower() for _a, _b, c in found[1:] if c]
        if any(t in _CD_VERBS or t in _POP_VERBS for t in bare):
            cur = None
    return out


# Title: where a run_command parameter does its work, for the confirm card
def command_run_folder(param, resolve=None):
    """(start folder, the folder its changing statements run in (None when a
    folder change could not be worked out), problem "" | "missing")."""
    text = str(param or "")
    if callable(resolve):
        try:
            text = resolve(text)
        except Exception:
            pass
    start, problem = command_start_folder(text)
    if problem:
        return start, start, problem
    rows = [(s, f) for s, f, cd in statement_folders(command_timeout(text)[1], start) if not cd]
    if not rows:
        return start, start, ""
    changing = [r for r in rows if command_is_mutating(r[0])] or rows
    return start, changing[-1][1], ""


# Title: a content-free label for a folder, for the audit trail
def folder_kind(path, api=None):
    """mistai (MistAI's own folder) | project (the open project) | repo
    (inside a git repository) | temp | home | user-folder (Desktop,
    Documents, Downloads...) | home-subfolder | other | unknown (None) |
    missing. Never the path itself."""
    import tempfile

    if path is None:
        return "unknown"
    if not os.path.isdir(path):
        return "missing"
    if own_folder_hit(path):
        return "mistai"
    n = _norm(path)

    # Title: whether the normalised path n is the folder f or inside it
    def inside(f):
        g = _norm(f)
        return bool(g) and (n == g or n.startswith(g.rstrip("\\") + "\\"))

    root = getattr(getattr(api, "workspace", None), "project_root", None)
    if isinstance(root, str) and root and inside(root):
        return "project"
    probe = os.path.abspath(path)
    for _ in range(40):
        if os.path.exists(os.path.join(probe, ".git")):
            return "repo"
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    if inside(tempfile.gettempdir()):
        return "temp"
    home = os.path.expanduser("~")
    if n == _norm(home):
        return "home"
    if any(inside(f) for f in _shell_folders()):
        return "user-folder"
    return "home-subfolder" if inside(home) else "other"


# Title: content-free audit fields for an action (lengths and a folder kind)
def audit_fields(action, param, api=None):
    text = str(param or "")
    if action != "run_command":
        return {"param_len": len(text)}
    resolve = getattr(api, "_resolve_path_placeholders", None)
    try:
        _start, where, problem = command_run_folder(text, resolve if callable(resolve) else None)
        kind = "missing" if problem else folder_kind(where, api)
    except Exception:
        kind = "unknown"
    return {"cmd_len": len(command_timeout(text)[1]), "folder": kind}


# ============================================================
# CLASSIFY: UI INPUT
# ============================================================

# Keys that put text into a field: a paste, or one character key.
PASTE_KEYS = frozenset({"ctrl+v", "shift+insert", "ctrl+shift+v"})
# Edit-like UIA types whose name is a field label (a Document's name is a
# file or page title, so it is not read as a label).
FIELD_TYPES = frozenset({"Edit", "ComboBox"})


# Title: the normalized chord an action will press
def pressed_chord(action, param):
    """press_key and hotkey: their keys (tools.normalize_chord), so both are
    judged the same way; type_search: the Enter it ends with; else ""."""
    if action == "type_search":
        return "enter"
    return normalize_chord(param) if action in KEY_PRESS_ACTIONS else ""


# Title: does this key action put text into the focused field?
def _enters_text(action, key):
    """type_text/type_search always; a key press only when it is a paste or
    one character (a digit, letter or symbol: a PIN typed key by key)."""
    if action in ("type_text", "type_search"):
        return True
    return key in PASTE_KEYS or (len(key) == 1 and key.isprintable() and not key.isspace())


# Title: the sensitive kind of the field with keyboard focus, if any
def focused_sensitive_kind(ctx):
    """config.sensitive_field_kind for the guard's UI context: the UIA
    password flag (any app), an Edit's name, and MistAI's browser's focused
    web field attributes."""
    web = ctx.web_field if isinstance(ctx.web_field, dict) else {}
    names = [ctx.focus_name] if ctx.focus_type in FIELD_TYPES else []
    names += [web.get(k) for k in ("label", "placeholder", "name", "id", "aria")]
    return sensitive_field_kind(*[n for n in names if n], input_type=web.get("type", ""),
                                autocomplete=web.get("autocomplete", ""),
                                is_password=bool(ctx.focus_password))


def _click_text(action, param):
    text = str(param or "")
    if action in ("click_on_text", "click_nth", "uia_click"):
        text = text.split("|", 1)[0]
    return text.strip()


# Title: plain words for what a held control may do
def _effect(name, delete_words="delete or remove something"):
    """The shared effect wording; the delete kind keeps this rule's words."""
    effect = risky_control_effect(name)
    return delete_words if effect == "delete or remove something" else effect


def _dialog_what(ctx):
    sentence = destructive_sentence(ctx.dialog_text) or destructive_sentence(ctx.title)
    what = plain_what(sentence) if sentence else (
        f"confirm '{ctx.title[:60]}'" if ctx.title else "confirm a delete dialog")
    return what


def classify_ui(action, param, ctx, row=None):
    """Decision for one UI input action. ``row``: the numbered control a
    uia_click targets ({"type", "name", "popup"}), when it is a number."""
    key = pressed_chord(action, param)
    pressed = set(key.split("+")) - {""}
    activates = bool(pressed & ACTIVATE_KEYS)
    target_name = (row or {}).get("name") or (_click_text(action, param) if action in (
        "uia_click", "click_on_text", "click_nth") else "")

    # Sensitive fields (config SENSITIVE FIELDS): no typing, pasting or
    # character keys into a password, PIN, one-time code, card or SSN field,
    # in any app or web page. Refused outright: the user types it.
    if action in KEY_ACTIONS and _enters_text(action, key):
        kind = focused_sensitive_kind(ctx)
        if kind:
            return Decision("refuse", "typing into a sensitive field", window=ctx.title,
                            password=True, refusal=sensitive_field_refusal(
                                kind, "the field with keyboard focus"))

    # (a) type_text into a file/list/tree item: its Ctrl+A + Delete (or the
    # paste) would act on the selected items, not on a text field.
    if action in ("type_text", "type_search") and ctx.known:
        if ctx.focus_is_item:
            return Decision("refuse", "typing into a list item", window=ctx.title,
                            control=ctx.focus_name, refusal=(
                f"NOT SENT: keyboard focus is on a {ctx.focus_type} ('{ctx.focus_name[:60]}'), not "
                "a text field; typing there would select all items and press Delete. Nothing "
                "was typed. Click the text field first (ui_elements, then uia_click its number)."))
        if ctx.focus_type in BUTTON_TYPES and is_destructive_name(ctx.focus_name):
            return Decision("refuse", "typing onto a destructive button", window=ctx.title,
                            control=ctx.focus_name, refusal=(
                f"NOT SENT: keyboard focus is on the '{ctx.focus_name[:60]}' button; typing "
                "could press it. Nothing was typed."))

    # (c) a dialog that asks to delete/erase/overwrite: anything but backing out.
    if ctx.known and ctx.dialog_destructive:
        what = _dialog_what(ctx)
        backing_out = (
            (action in KEY_PRESS_ACTIONS and (key in NAV_KEYS or key in ("alt+f4", "shift+tab") or (
                key in ACTIVATE_KEYS and ctx.focus_type in BUTTON_TYPES and is_safe_name(ctx.focus_name))))
            or (action in ("uia_click", "click_on_text", "click_nth") and is_safe_name(target_name))
        )
        if not backing_out:
            return _confirm("delete dialog in front", what, ctx, control=target_name or ctx.focus_name)

    # (b) Enter/Space on a dialog with a destructive button, when that button
    # has focus or the focus is unknown (Enter may press the default one).
    if (activates and ctx.known and ctx.destructive_buttons
            and not (ctx.focus_type in BUTTON_TYPES and not is_destructive_name(ctx.focus_name))):
        name = ctx.focus_name if is_destructive_name(ctx.focus_name) else ctx.destructive_buttons[0]
        return _confirm("destructive dialog button", f"press '{name[:60]}' in '{ctx.title[:50]}'",
                        ctx, control=name,
                        question=f"Press '{name[:60]}' in '{ctx.title[:50]}'? It may "
                                 f"{_effect(name, 'delete or discard something')}.")

    # (b) activating a control whose name deletes/erases/overwrites.
    if action in ("uia_click", "click_on_text", "click_nth") and is_destructive_name(target_name):
        return _confirm("destructive control", f"click '{target_name[:60]}'"
                        + (f" in '{ctx.title[:50]}'" if ctx.title else ""), ctx, control=target_name,
                        question=f"Click '{target_name[:60]}'? It may {_effect(target_name)}.")
    if (activates and ctx.focus_type in BUTTON_TYPES
            and is_destructive_name(ctx.focus_name)):
        return _confirm("destructive control focused", f"press '{ctx.focus_name[:60]}'", ctx,
                        control=ctx.focus_name,
                        question=f"Press '{ctx.focus_name[:60]}'? It may {_effect(ctx.focus_name)}.")

    # (a) Delete keys on a file/list/tree item (never in a text field).
    if action in KEY_PRESS_ACTIONS:
        if pressed & DELETE_KEYS:
            permanent = "shift" in pressed
            if ctx.known and ctx.focus_is_item:
                name = ctx.focus_name[:60]
                what = (f"{'permanently ' if permanent else ''}delete the selected item(s)"
                        + (f" ('{name}')" if name else ""))
                return _confirm("delete key on a list item", what, ctx, control=ctx.focus_name)
            if permanent and not (ctx.known and ctx.focus_is_text):
                return _confirm("permanent delete key", "permanently delete the selection "
                                "(Shift+Delete)", ctx, control=ctx.focus_name)
    return Decision(window=ctx.title, control=target_name or ctx.focus_name)


# ============================================================
# CLASSIFY: FILES AND COMMANDS
# ============================================================

_GIT_C_RX = re.compile(r"(?<![\w-])git(?:\.exe)?\s+-C\s+(\"[^\"]*\"|'[^']*'|\S+)", re.I)


# Title: a hold for a command touching a protected location
def _protected_decision(hit, deleting):
    what = f"{'delete' if deleting else 'change'} files in the protected location {hit}"
    d = _confirm("protected location", what)
    d.protected = hit
    d.warning = f"Warning: this would {what}."
    return d


# Title: the strong hold for a command acting inside MistAI's own folder
def _own_folder_decision(own, deleting):
    what = f"{'delete' if deleting else 'change'} files inside MistAI's own folder {own}"
    d = _confirm("mistai folder", what,
                 question=f"Warning: this would {what}. That can break MistAI. Proceed?")
    d.protected = own
    d.warning = f"Warning: this would {what}. That can break MistAI."
    return d


# Title: a statement's targets in a known folder, and whether the folder itself was used
def _statement_targets(stmt, folder):
    """(paths, used the folder): relative arguments are joined to ``folder``;
    a statement with no path argument also works in the folder (used)."""
    paths, used = [], False
    for t, pathish in _path_tokens(stmt):
        if _ABS_PATH_RX.match(t):
            paths.append(t)
        elif pathish or os.path.exists(os.path.join(folder, t)):
            paths.append(os.path.join(folder, t))
            used = True
    return paths, used or not paths


# Title: the guard's decision for one run_command parameter
def classify_command(param, entries, cwd=None):
    """Protected-location check for run_command. ``cwd`` is the folder it
    starts in (None = the [in=] folder or home, like the action). Each
    statement's relative paths resolve from the folder it really runs in
    (cd / Set-Location / Push-Location followed); a delete that names no path
    acts on that folder; anything inside MistAI's own folder gets the strong
    warning; a delete after a folder change that cannot be worked out asks."""
    start = cwd
    if start is None:
        start, problem = command_start_folder(param)
        if problem:
            return Decision()            # nothing runs: the action says the folder is missing
    command = command_timeout(param)[1]
    mutating = command_is_mutating(command)
    if not mutating and command_read_only_tier(command):
        return Decision()                # on the read-only allowlist
    deleting = bool(_DELETE_VERB_RX.search(command) or GIT_DESTRUCTIVE_RX.search(command))
    targets, own, unknown = [], "", False
    for stmt, folder, is_cd in statement_folders(command, start):
        if is_cd:
            continue
        acts = not command_read_only_tier(stmt)        # anything off the allowlist
        stmt_deletes = bool(_DELETE_VERB_RX.search(stmt) or GIT_DESTRUCTIVE_RX.search(stmt))
        if folder is None:
            toks = list(_path_tokens(stmt))
            absolute = [t for t, _p in toks if _ABS_PATH_RX.match(t)]
            targets += absolute if (mutating or acts) else []
            if stmt_deletes and (not absolute or any(p and not _ABS_PATH_RX.match(t)
                                                     for t, p in toks)):
                unknown = True
            continue
        paths, used = _statement_targets(stmt, folder)
        targets += paths if (mutating or acts) else []
        if GIT_DESTRUCTIVE_RX.search(stmt):
            m = _GIT_C_RX.search(stmt)
            targets.append(_expand(m.group(1).strip('"\'')) if m else folder)
        if stmt_deletes and not paths:
            targets.append(folder)       # e.g. Get-ChildItem -File | Remove-Item
        if used and acts:
            own = own or own_folder_hit(folder)
    for p in targets:
        own = own or own_folder_hit(p)
    if own:
        return _own_folder_decision(own, deleting)
    if not mutating:
        return Decision()                # only MistAI's own folder is checked for these
    for p in targets:
        hit = display(protected_hit(p, entries, deleting=deleting))
        if hit:
            return _protected_decision(hit, deleting)
    if unknown:
        what = "delete files in a folder the command switches to that could not be worked out"
        d = _confirm("unknown folder", what)
        d.warning = ("Warning: this command changes folder in a way I can't follow, so I can't "
                     "tell which files it would delete.")
        return d
    return Decision()


def classify_paths(action, param, entries, resolve=None, cwd=None):
    """Protected-location check for commands and file tools; Decision."""
    text = str(param or "")
    if callable(resolve):
        try:
            text = resolve(text)
        except Exception:
            pass
    if action == "run_command":
        return classify_command(text, entries, cwd)
    if action in FILE_WRITE_ACTIONS:
        path = text.split("|||", 1)[0].strip().strip('"')
        if path and os.path.exists(_expand(path)):
            hit = display(protected_hit(path, entries, deleting=False))
            if hit:
                d = _confirm("protected location", f"overwrite {path} in the protected location {hit}")
                d.protected = hit
                return d
        return Decision()
    if action == "move_files":
        src = text.split("|", 1)[0]
        for p in [s.strip() for s in re.split(r"[;\n]", src) if s.strip()]:
            hit = display(protected_hit(p, entries, deleting=True))
            if hit:
                d = _confirm("protected location", f"move files out of the protected location {hit}")
                d.protected = hit
                return d
    return Decision()


# ============================================================
# CLASSIFY
# ============================================================

def classify(action, param, ctx=None, row=None, entries=(), resolve=None, cwd=None):
    """One Decision for an action about to run. A UI hold that names a
    protected location (dialog text, selected item, target name) is marked
    protected too."""
    ctx = ctx or UIContext()
    if action in UI_INPUT_ACTIONS:
        d = classify_ui(action, param, ctx, row)
        if d.held and entries:
            hit = protected_in_text(ctx.dialog_text, entries) if ctx.dialog_destructive else ""
            if not hit and d.reason in ("delete key on a list item", "permanent delete key"):
                hit = protected_name_hit(ctx.focus_name, entries)
            d.protected = d.protected or (display(hit) if hit else "")
        return d
    return classify_paths(action, param, entries, resolve=resolve, cwd=cwd)


# ============================================================
# READING THE UI (REAL DESKTOP)
# ============================================================
# The foreground window (handle, title, class, size, owner), the focused
# element (UIA type, name, password) and, for a dialog-like window (class
# #32770, an owned window, or a small one), the names of its text and
# buttons. In a thread with PROBE_BUDGET_S; anything unread stays empty.

PROBE_BUDGET_S = 0.8
DIALOG_MAX_SIZE = (900, 500)
DIALOG_TEXT_CHARS = 2000


def read_ui_context(budget=PROBE_BUDGET_S):
    box = {}

    def run():
        try:
            import win32gui

            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            cls = win32gui.GetClassName(hwnd)
            title = win32gui.GetWindowText(hwnd)
            owned = bool(win32gui.GetWindow(hwnd, 4))           # GW_OWNER
            # A small window counts only without a maximize box (a dialog,
            # not a narrow app window such as a resized Notepad).
            style = win32gui.GetWindowLong(hwnd, -16)            # GWL_STYLE
            small = ((r - l) <= DIALOG_MAX_SIZE[0] and (b - t) <= DIALOG_MAX_SIZE[1]
                     and not style & 0x00010000)                 # WS_MAXIMIZEBOX
            from .config import never_read

            ctx = UIContext(known=True, hwnd=hwnd, title=title, cls=cls,
                            is_dialog=cls == "#32770" or owned or small,
                            never_read=never_read(hwnd))
            box["ctx"] = ctx
            try:
                from .click_handler import _uia

                iuia = _uia()
                f = iuia.iuia.GetFocusedElement()
                ctx.focus_type = iuia.known_control_type_ids.get(f.CurrentControlType, "")
                ctx.focus_name = " ".join(str(f.CurrentName or "").split())[:200]
                ctx.focus_password = bool(f.CurrentIsPassword)
            except Exception:
                pass
            if ctx.is_dialog:
                from .click_handler import read_controls

                # Read locally even in a never-read app (the safety check needs
                # the names); redact_never_read keeps them out of every output.
                rows = read_controls(hwnd, budget=max(0.2, budget - 0.3),
                                     guard_local=True).get("rows") or []
                names = [title] + [r["name"] for r in rows if r.get("name")
                                   and r.get("type") in ("Text", "Button", "SplitButton", "Edit",
                                                         "Document", "Pane", "Window", "Group")]
                ctx.dialog_text = " \n".join(dict.fromkeys(names))[:DIALOG_TEXT_CHARS]
                ctx.buttons = tuple(r["name"] for r in rows
                                    if r.get("type") in ("Button", "SplitButton") and r.get("name"))
        except Exception as e:
            box["error"] = type(e).__name__

    th = threading.Thread(target=run, daemon=True, name="GuardProbe")
    th.start()
    th.join(budget + 0.3)
    return box.get("ctx") or UIContext()


# ============================================================
# GATE
# ============================================================
# gate(api, action, param) -> (Decision, outcome, text). outcome: allow,
# approved, denied, refused, unattended, no-prompt, stopped; text is the
# model's observation when the action must not run (else "").
#
# The question goes through api._guard_ask(question) -> "yes" | "no" |
# "unclear" | None (stopped), which AgentLoop sets around each executor
# call (its _ask_confirmation: Yes/No prompt, voice in voice mode, one retry
# on unclear). api._guard_preapproved == (action, param, reason) only when
# the loop's own gate showed this guard's question for this step and this
# hold's reason (a different gate question, or a different hold now, asks
# again): the first question is not asked twice. A protected location always
# asks its second question. Logs fixed labels only.

def _row_for(api, action, param):
    if action != "uia_click":
        return None
    ref = getattr(api, "_control_ref", None)
    nums = getattr(api, "_control_numbers", None)
    if not (callable(ref) and callable(nums)):
        return None
    try:
        num = ref(param)
        got = nums().get(num) if num is not None else None
        return got[1] if got else None
    except Exception:
        return None


def preview(api, action, param):
    """The Decision for an action, reading the UI now (never asks)."""
    ctx = UIContext()
    if action in UI_INPUT_ACTIONS:
        reader = getattr(api, "_guard_ui_context", None)
        try:
            ctx = reader() if callable(reader) else UIContext()
        except Exception:
            ctx = UIContext()
    resolve = getattr(api, "_resolve_path_placeholders", None)
    try:
        entries = protected_entries(api)
    except Exception:
        entries = []
    try:
        d = classify(action, param, ctx, row=_row_for(api, action, param), entries=entries,
                     resolve=resolve if callable(resolve) else None)
        d.password = bool(d.password or (ctx.focus_password and action in KEY_ACTIONS))
        return redact_never_read(d) if ctx.never_read else d
    except Exception as e:
        print(f"[Guard] check failed ({type(e).__name__}); allowed")
        return Decision()


# ============================================================
# NEVER-READ APPS
# ============================================================
# In a never-read app's window (config NEVER-READ APPS) the guard still reads
# the dialog and button names to decide, but none of them leaves this module:
# the question, the model's observation, the audit line and the logs get
# generic wording (NEVER_READ_WHAT) instead of names or titles.

NEVER_READ_WHAT = "act on a dialog or control in an app on your never-read list that may delete or discard something"


def redact_never_read(d):
    """A held decision in a never-read window, with every name removed."""
    from .config import NEVER_READ_AUDIT

    d.window = NEVER_READ_AUDIT
    d.control = NEVER_READ_AUDIT if d.control else ""
    if not d.held:
        return d
    d.what = NEVER_READ_WHAT
    d.question = NEVER_READ_WHAT[:1].upper() + NEVER_READ_WHAT[1:] + "?"
    if d.refusal:
        d.refusal = ("NOT SENT: in a window of an app on the user's never-read list, this "
                     "input would land on a list item or a destructive control. Nothing was "
                     "sent. Ask the user (ask_user) or stop.")
    return d


# Title: the display parts of a held action's question (None = show it as is)
def hold_card(action, param, d, api=None, again=False):
    """A command, or a hold that names a protected location: the path goes on
    its own labeled line and the command or file in its own box. again: the
    second ask for a protected location."""
    command = action == "run_command"
    if not command and not d.protected:
        return None
    detail, label, folder, folder_label = str(param or "").strip(), "Parameter", "", "Folder"
    if command:
        detail, label = hide_outgoing_secrets(command_timeout(param)[1].strip()), "Command"
        start, folder, _problem = command_run_folder(
            param, getattr(api, "_resolve_path_placeholders", None))
        folder = folder or f"not certain: the command switches folders (it starts in {start})"
    elif action in FILE_WRITE_ACTIONS:
        detail, label = detail.split("|||", 1)[0].strip(), "File"
    elif action != "move_files":
        detail = ""                       # a key or a click: nothing long to box
    warning = d.warning
    question = "Run this command?" if command else "Go ahead?"
    if d.protected:
        first = d.what.split(" ", 1)[0]
        verb = {"delete": "delete files", "permanently": "permanently delete",
                "change": "change files", "overwrite": "overwrite a file",
                "move": "move files out of"}.get(first, "go ahead")
        own = d.reason == "mistai folder"
        place = "MistAI's own folder" if own else "a protected location"
        at = "" if first == "move" else " in"
        question = f"Really {verb}{at} {place}?" if verb != "go ahead" else f"Go ahead in {place}?"
        if again:
            question += " Say yes again only if you are sure."
            warning = ""
        if command:
            # Both folders matter: the one it runs in and the one it touches.
            warning = warning or f"Protected location: {d.protected}"
        else:
            folder = d.protected
            folder_label = "MistAI's own folder" if own else "Protected location"
    return confirm_card(question, detail, label, folder=folder, folder_label=folder_label,
                        warning=warning)


# Title: what the voice says for a hold (core/spoken.py), beside its card
def _attach_spoken(api, question, action, param, d, again=False):
    from . import spoken                  # imported here: spoken reads this module's verbs

    folder = ""
    if action == "run_command":
        folder = command_run_folder(param, getattr(api, "_resolve_path_placeholders", None))[1]
    spoken.set_spoken_question(
        api, question, lambda: spoken.for_hold(action, param, d, folder=folder or "", again=again))


def _ask(api, question, reason=""):
    ask = getattr(api, "_guard_ask", None)
    if not callable(ask):
        return "no-prompt"
    try:
        params = inspect.signature(ask).parameters
    except (TypeError, ValueError):
        params = {}
    try:
        if "reason" in params:
            # A fixed id from the hold's label ("[Confirm] asked: reason=guard_...").
            return ask(question, reason=reason_id(reason, "guard_"))
        return ask(question)
    except Exception:
        return "no"


def gate(api, action, param):
    d = preview(api, action, param)
    if not d.held:
        return d, "allow", ""
    print(f"[Guard] held ({d.reason}){' protected' if d.protected else ''}")
    if d.verdict == "refuse":
        print("[Guard] refused: nothing sent")
        return d, "refused", blocked_text(d)
    if unattended_mode():
        print("[Guard] blocked (unattended: nobody to ask)")
        return d, "unattended", blocked_text(d, "nobody can approve it in an unattended run")
    pre = getattr(api, "_guard_preapproved", None) == (action, str(param), d.reason)
    if not pre:
        set_confirm_card(api, d.question, hold_card(action, param, d, api))
        _attach_spoken(api, d.question, action, param, d)
        verdict = _ask(api, d.question, d.reason)
        if verdict != "yes":
            outcome = {"no-prompt": "no-prompt", None: "stopped"}.get(verdict, "denied")
            print(f"[Guard] blocked ({outcome})")
            why = {"no-prompt": "there was no way to ask the user",
                   "stopped": "the task was stopped"}.get(outcome, "the user did not approve it")
            return d, outcome, blocked_text(d, why)
    if d.protected:
        again = (f"{d.protected} is a protected location. Really {d.what}? "
                 "Say yes again only if you are sure.")
        set_confirm_card(api, again, hold_card(action, param, d, api, again=True))
        _attach_spoken(api, again, action, param, d, again=True)
        verdict = _ask(api, again, "protected location")
        if verdict != "yes":
            outcome = {"no-prompt": "no-prompt", None: "stopped"}.get(verdict, "denied")
            print(f"[Guard] blocked ({outcome}, protected location)")
            return d, outcome, blocked_text(d, "the user did not confirm the protected location")
    print("[Guard] approved: runs once")
    return d, "approved", ""
