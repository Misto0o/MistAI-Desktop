# ============================================================
# LIVE STATE MODULE
# ============================================================
#
# Background desktop state: the event bus, the one owner of the Windows
# clipboard, the live state tracker (foreground window, apps, CPU/RAM) and
# the watchers that turn state and file changes into events.
#
# SECTION INDEX
#   1. EVENT BUS
#   2. EVENT NAMES
#   3. EVENT RECORD
#   4. EVENT DISPATCHER
#   5. CLIPBOARD OWNER
#   6. CLIPBOARD LOCK AND CACHE
#   7. CLIPBOARD HOLDER LABEL
#   8. CLIPBOARD RETRY DELAYS
#   9. OPENING THE CLIPBOARD
#   10. CLIPBOARD TEXT DECODING
#   11. CLIPBOARD READ
#   12. CLIPBOARD WRITE
#   13. CLIPBOARD CIRCUIT BREAKER
#   14. CLIPBOARD PEEK
#   15. UNICODE KEYSTROKE LIMITS
#   16. SENDINPUT KEYBOARD STRUCT
#   17. SENDINPUT MOUSE STRUCT
#   18. SENDINPUT INPUT STRUCT
#   19. UNICODE KEYSTROKE TYPING
#   20. OPEN APPS DESCRIPTION
#   21. WINDOW OWNERSHIP
#   22. UWP FRAME APPS
#   23. VISIBLE WINDOW PROCESSES
#   24. WINDOW EVENTS
#   25. WINDOW EVENT SETTINGS
#   26. WINDOW EVENT STATE
#   27. WINEVENT HOOK
#   28. PLAYWRIGHT BROWSER WINDOW
#   29. WINDOW SETTLE
#   30. LIVE STATE TRACKER
#   31. WATCHERS
#   32. OPTIONAL FILE WATCHING LIBRARY
#   33. STATE WATCHER
#   34. FILE EVENT HANDLER
#   35. FILE WATCHER
#   36. WINDOW IN FRONT FOR READING
#   37. TALK SHORTCUT HOTKEY
#   38. JOB RUNNER
#   39. TASK PAUSE
#   40. USER INPUT WATCH
#   41. WATCHING A WINDOW
# ============================================================

"""
core/live_state.py — tracks foreground window, open apps, clipboard, CPU/RAM.
"""

import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from queue import Empty, Queue
import ctypes
import os
import random

import psutil
import pyautogui

from . import live_state as clipboard, live_state as events
from .config import (
    log_error,
    never_read,
    never_read_label,
    window_events_enabled,
    TRACKED_APPS,
    TRACKED_PROCESS_NAMES,
    is_self_process,
    normalize_process_name,
    process_matches,
    log_text,
    verbose_logs,
)


# ============================================================
# EVENT BUS
# ============================================================

# core/events.py — internal event bus (design doc #4).
#
# Components publish and subscribe to named events instead of polling each
# other's state. Dispatch happens on ONE dedicated thread so:
# - publish() never blocks the caller (it's just a queue put)
# - a crashing subscriber can never take down the publisher
# - event ordering is deterministic
#
# Rules for subscribers: callbacks must be FAST (<~10ms). Anything heavy
# (vision calls, disk walks) should hand off to its own thread.
#
# Event names are plain strings; the canonical set lives below so every
# name is grep-able. Unknown names are allowed (forward compatible) --
# USBInserted / NetworkConnected are reserved here even though no watcher
# emits them yet.

# ============================================================
# EVENT NAMES
# ============================================================

WINDOW_FOCUSED = "WindowFocused"
WINDOW_OPENED = "WindowOpened"
WINDOW_CLOSED = "WindowClosed"

FILE_CREATED = "FileCreated"
FILE_MODIFIED = "FileModified"
FILE_DELETED = "FileDeleted"
DOWNLOAD_COMPLETED = "DownloadCompleted"

CLIPBOARD_CHANGED = "ClipboardChanged"
PROCESS_STARTED = "ProcessStarted"
PROCESS_EXITED = "ProcessExited"

ACTION_EXECUTED = "ActionExecuted"
ACTION_FAILED = "ActionFailed"
# AgentLoop: {"action"} just before a step runs; {"action": "done", "speech"}
# for the final answer; {"action": "failed"} when the agent call fails (the network
# sentence). For the floating orb and its panels only; never logged.
AGENT_STEP = "AgentStep"
# core/floating_orb.py orb_signal: {"signal": started|finished|planning|reading|
# waiting, "on", ...} from PlanRunner, the loop and Api; every task, one-node
# ones too. Only while the floating orb is shown; for it and its panels only;
# never logged.
ORB_SIGNAL = "OrbSignal"
# core/floating_orb.py point_before_click: {"rect": (l, t, r, b), "seq"} just
# before a click is sent, only while the orb is shown with flight and the
# pointer on; the orb flies beside the rect. Never logged.
ORB_POINT = "OrbPoint"

TASK_STARTED = "TaskStarted"
TASK_PHASE_DONE = "TaskPhaseDone"
TASK_COMPLETED = "TaskCompleted"
TASK_FAILED = "TaskFailed"
TASK_PAUSED = "TaskPaused"

PROJECT_SET = "ProjectSet"

USB_INSERTED = "USBInserted"            # reserved -- no watcher yet
NETWORK_CONNECTED = "NetworkConnected"  # reserved -- no watcher yet


# ============================================================
# EVENT RECORD
# ============================================================

@dataclass
class Event:
    name: str
    data: dict = field(default_factory=dict)
    source: str = ""
    ts: float = field(default_factory=time.time)

    def __repr__(self):
        keys = ",".join(list(self.data.keys())[:4])
        return f"Event({self.name}, {{{keys}}}, src={self.source})"


# ============================================================
# EVENT DISPATCHER
# ============================================================

class EventBus:
    """Thread-safe pub/sub with a single dispatch thread and a small
    ring-buffer history for debugging ('what just happened?')."""

    def __init__(self, history=200):
        self._subs = {}     # event name -> list[callback]
        self._all = []      # wildcard subscribers
        self._lock = threading.RLock()
        self._q = Queue()
        self._history = deque(maxlen=history)
        self._running = True
        self._thread = threading.Thread(target=self._pump, daemon=True, name="EventBus")
        self._thread.start()

    # -- Subscribe -----------------------------------------------------------

    def subscribe(self, name, callback):
        """Subscribe to one event name. Returns an unsubscribe function."""
        with self._lock:
            self._subs.setdefault(name, []).append(callback)

        def _unsub():
            with self._lock:
                try:
                    self._subs.get(name, []).remove(callback)
                except ValueError:
                    pass
        return _unsub

    def subscribe_all(self, callback):
        """Subscribe to every event (loggers, debuggers)."""
        with self._lock:
            self._all.append(callback)

        def _unsub():
            with self._lock:
                try:
                    self._all.remove(callback)
                except ValueError:
                    pass
        return _unsub

    # -- Publish -------------------------------------------------------------

    def publish(self, name_or_event, data=None, source=""):
        """Non-blocking. Accepts either an Event or (name, data, source)."""
        if isinstance(name_or_event, Event):
            ev = name_or_event
        else:
            ev = Event(name_or_event, data or {}, source)
        self._q.put(ev)

    # -- Waiting (used by verification: 'did the process actually start?') ---

    def wait_for(self, name, timeout=5.0, predicate=None):
        """Block until an event with this name (matching predicate, if any)
        arrives, or timeout. Returns the Event or None."""
        got = threading.Event()
        holder = {}

        def _cb(ev):
            if predicate is None or predicate(ev):
                holder["ev"] = ev
                got.set()

        unsub = self.subscribe(name, _cb)
        try:
            got.wait(timeout=timeout)
            return holder.get("ev")
        finally:
            unsub()

    # -- Internals -----------------------------------------------------------

    def _pump(self):
        while self._running:
            try:
                ev = self._q.get(timeout=0.5)
            except Empty:
                continue
            self._history.append(ev)
            with self._lock:
                targets = list(self._subs.get(ev.name, [])) + list(self._all)
            for cb in targets:
                try:
                    cb(ev)
                except Exception as e:
                    print(f"[EventBus] Subscriber error on {ev.name}: {log_error(e)}")

    def recent(self, n=20, name=None):
        evs = list(self._history)
        if name:
            evs = [e for e in evs if e.name == name]
        return evs[-n:]

    def stop(self):
        self._running = False


# ============================================================
# CLIPBOARD OWNER
# ============================================================

# core/clipboard.py -- the one place MistAI opens the Windows clipboard.
#
# Every open goes through `lock`, so the live-state watcher, get/set_clipboard
# and type_text's stage/paste/restore never overlap inside MistAI. The watcher
# uses `peek_text`, which opens the clipboard only when
# GetClipboardSequenceNumber changed. Logs here are content-free (a fixed label
# only: never process names, titles or clipboard text).

# ============================================================
# CLIPBOARD LOCK AND CACHE
# ============================================================

lock = threading.RLock()
_ours_open = 0               # >0 while one of our own helpers has it open
_cache = ""                  # last text seen or set (first 300 chars)
_cache_seq = None            # sequence number that `_cache` belongs to

RETRY_BUDGET_S = 1.5         # total waiting time while another app holds it
# OpenClipboard inside one helper: another process can hold the clipboard for
# a few ms (clipboard history, a viewer reacting to our last write), so the
# open is tried again after these short waits before the call reports busy.
OPEN_RETRY_DELAYS = (0.01, 0.02, 0.04)

_user32_typed = None


def _user32():
    """A private user32 with explicit 64-bit types for the clipboard helpers.
    Private (not ctypes.windll.user32, which every library shares and may
    retype): HWND/HANDLE results are pointer-sized, never the default c_int."""
    global _user32_typed
    if _user32_typed is None:
        from ctypes import wintypes

        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetClipboardSequenceNumber.argtypes = []
        u.GetClipboardSequenceNumber.restype = wintypes.DWORD
        u.GetOpenClipboardWindow.argtypes = []
        u.GetOpenClipboardWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        _user32_typed = u
    return _user32_typed


_kernel32_typed = None


def _kernel32():
    """A private kernel32 with explicit 64-bit types for the clipboard write.
    Private for the same reason as _user32: pyreadline3 (imported through
    pyautogui -> pyrect -> doctest -> pdb -> rlcompleter -> readline) retypes
    the SHARED ctypes.windll.kernel32.GlobalUnlock to take a 32-bit int."""
    global _kernel32_typed
    if _kernel32_typed is None:
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HGLOBAL
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = wintypes.LPVOID
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalUnlock.restype = wintypes.BOOL
        k.GlobalFree.argtypes = [wintypes.HGLOBAL]
        k.GlobalFree.restype = wintypes.HGLOBAL
        _kernel32_typed = k
    return _kernel32_typed


def _seq():
    try:
        return _user32().GetClipboardSequenceNumber()
    except Exception:
        return None


# ============================================================
# CLIPBOARD HOLDER LABEL
# ============================================================

def holder():
    """Who holds the clipboard right now: self | other | unknown."""
    if _ours_open > 0:
        return "self"
    try:
        from ctypes import wintypes

        u = _user32()
        hwnd = u.GetOpenClipboardWindow()
        if not hwnd:
            return "unknown"      # not open, or opened with no window handle
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return "self" if pid.value == os.getpid() else "other"
    except Exception:
        return "unknown"


# ============================================================
# CLIPBOARD RETRY DELAYS
# ============================================================

def retry_delays(budget=RETRY_BUDGET_S):
    """Short jittered waits (~50 ms growing to ~300 ms) summing to <= budget."""
    out, total, base = [], 0.0, 0.05
    while True:
        d = base * random.uniform(0.7, 1.3)
        if total + d > budget:
            return out
        out.append(d)
        total += d
        base = min(base + 0.05, 0.3)


# ============================================================
# OPENING THE CLIPBOARD
# ============================================================

def _open(win32clipboard):
    """OpenClipboard, tried again after OPEN_RETRY_DELAYS while another
    process holds it; raises the last error if it never opens."""
    for delay in OPEN_RETRY_DELAYS + (None,):
        try:
            win32clipboard.OpenClipboard()
            return
        except Exception:
            if delay is None:
                raise
            time.sleep(delay)


def _open_and(fn):
    """Open (with a short retry), run fn(win32clipboard), always close.
    Raises if it can't open. The memory behind SetClipboardData is pywin32's:
    it allocates the moveable global block and the clipboard owns it once
    the set succeeds; nothing here allocates or frees Windows memory."""
    global _ours_open
    import win32clipboard
    with lock:
        _open(win32clipboard)
        _ours_open += 1
        try:
            return fn(win32clipboard)
        finally:
            _ours_open -= 1
            try:
                win32clipboard.CloseClipboard()
            except Exception:
                pass


# ============================================================
# CLIPBOARD TEXT DECODING
# ============================================================

def _text_of(w):
    if w.IsClipboardFormatAvailable(w.CF_UNICODETEXT):
        return str(w.GetClipboardData(w.CF_UNICODETEXT))
    return ""


# ============================================================
# CLIPBOARD READ
# ============================================================

def read_text():
    """The whole clipboard text ("" when none), or None if it can't be read."""
    try:
        return _open_and(_text_of)
    except Exception:
        return None


# ============================================================
# CLIPBOARD WRITE
# ============================================================

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _write_unicode(text):
    """SetClipboardData(CF_UNICODETEXT) with our own memory block; the
    clipboard must be open (and emptied) by this thread.

    Never pywin32's SetClipboardData with a str: pywin32 311 takes a str that
    int() accepts ("37", "3", " 007") as a HANDLE number, so typing digits
    (Calculator) handed Windows a bogus handle that the next write freed --
    heap corruption 0xC0000374 in _set ("12", "-5": 'The handle is invalid').

    Ownership: a moveable block of (UTF-16 units + 1) * 2 bytes, NUL
    included; unlocked before SetClipboardData; the system owns it once that
    succeeds (never freed then), freed here on any failure."""
    data = str(text or "").encode("utf-16-le") + b"\x00\x00"
    k, u = _kernel32(), _user32()
    handle = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    owned_by_clipboard = False
    try:
        ptr = k.GlobalLock(handle)
        if not ptr:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            k.GlobalUnlock(handle)
        if not u.SetClipboardData(CF_UNICODETEXT, handle):
            raise ctypes.WinError(ctypes.get_last_error())
        owned_by_clipboard = True
    finally:
        if not owned_by_clipboard:
            k.GlobalFree(handle)


def set_text(text):
    """Put text on the clipboard. False if it could not be opened or set;
    logs `[TypeText] clipboard busy holder=...` on failure."""
    global _cache, _cache_seq

    opened = []

    def _set(w):
        opened.append(True)
        w.EmptyClipboard()
        _write_unicode(text)

    try:
        _open_and(_set)
    except Exception as e:
        # busy = it could not be opened (another holder); denied = opened but
        # the write was refused (e.g. a policy). Labels and the Win32 code only.
        code = getattr(e, "winerror", None)
        print(f"[TypeText] clipboard {'denied' if opened else 'busy'} holder={holder()}"
              + (f" code={code}" if isinstance(code, int) else ""))
        return False
    # Our own write must not make the watcher reopen the clipboard mid-paste.
    _cache, _cache_seq = (text or "")[:300], _seq()
    return True


# ============================================================
# CLIPBOARD CIRCUIT BREAKER
# ============================================================

class Breaker:
    """After ``fails`` consecutive type_text staging failures within
    ``window`` s, short text goes straight to key events for ``hold`` s.
    A successful staging closes it. Logs `[TypeText] clipboard breaker
    open|closed` once per change."""

    def __init__(self, fails=2, window=60.0, hold=60.0):
        self.fails, self.window, self.hold = fails, window, hold
        self._failed = []
        self._until = 0.0

    def is_open(self, now=None):
        now = time.monotonic() if now is None else now
        if self._until and now >= self._until:
            self._until = 0.0
            print("[TypeText] clipboard breaker closed")
        return bool(self._until)

    def record(self, ok, now=None):
        now = time.monotonic() if now is None else now
        if ok:
            if self._until:
                print("[TypeText] clipboard breaker closed")
            self._failed, self._until = [], 0.0
            return
        self._failed = [t for t in self._failed if now - t < self.window] + [now]
        if len(self._failed) >= self.fails and not self.is_open(now):
            self._failed, self._until = [], now + self.hold
            print("[TypeText] clipboard breaker open")


# ============================================================
# CLIPBOARD PEEK
# ============================================================

def peek_text(limit=300):
    """Watcher read: reopen the clipboard only if its sequence number moved."""
    global _cache, _cache_seq
    seq = _seq()
    if seq is not None and seq == _cache_seq:
        return _cache[:limit]
    text = read_text()
    if text is None:
        return _cache[:limit]         # busy: keep the old value, retry next poll
    _cache, _cache_seq = text[:300], seq
    return _cache[:limit]


# ============================================================
# UNICODE KEYSTROKE LIMITS
# ============================================================

# -- keyboard fallback ------------------------------------------------------
SEND_MAX_CHARS = 200


def can_send_as_keys(text):
    return bool(text) and len(text) <= SEND_MAX_CHARS and "\n" not in text and "\r" not in text


# ============================================================
# SENDINPUT KEYBOARD STRUCT
# ============================================================

class _KI(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.c_size_t)]


# ============================================================
# SENDINPUT MOUSE STRUCT
# ============================================================

class _MI(ctypes.Structure):      # only here so the union has the right size
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]


# ============================================================
# SENDINPUT INPUT STRUCT
# ============================================================

class _IN(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KI), ("mi", _MI)]
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


# ============================================================
# UNICODE KEYSTROKE TYPING
# ============================================================

def send_unicode(text):
    """Type text with SendInput KEYEVENTF_UNICODE events. Never sends Enter
    (callers pass no newlines). True if every event was accepted."""
    units = text.encode("utf-16-le")
    codes = [int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)]
    events = []
    for c in codes:
        for flags in (0x0004, 0x0004 | 0x0002):      # UNICODE, UNICODE|KEYUP
            events.append(_IN(type=1, ki=_KI(0, c, flags, 0, 0)))
    arr = (_IN * len(events))(*events)
    sent = ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(_IN))
    time.sleep(0.05)
    return sent == len(events)


# ============================================================
# OPEN APPS DESCRIPTION
# ============================================================

def describe_open_apps(snap, limit=20):
    """'code, discord (background), notepad' -- "background" = the app has a
    process but no visible window (tray apps, Win11 Notepad's broker), so
    switch_app has nothing to focus."""
    background = set(snap.get("background_apps", []))
    apps = snap.get("open_apps", [])[:limit]
    return ", ".join(f"{a} (background)" if a in background else a for a in apps)


# ============================================================
# WINDOW OWNERSHIP
# ============================================================

def window_belongs_to(hwnd, app_lower):
    """Does this top-level window belong to the app? By owning process;
    UWP/Store apps (Calculator, Settings) are drawn inside an
    ApplicationFrameHost window, so there the app's process owns a CHILD
    window -- and while the app is suspended (or gone, leaving the frame
    behind) even that child is detached, leaving only the frame's title
    ("Calculator") to go by."""
    import win32gui
    import win32process

    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    name = psutil.Process(pid).name()
    if is_self_process(name, pid):
        return False
    if process_matches(app_lower, name):
        return True
    if win32gui.GetClassName(hwnd) != "ApplicationFrameWindow":
        return False
    child_pids = set()

    def _child(c, _):
        child_pids.add(win32process.GetWindowThreadProcessId(c)[1])
        return True

    try:
        win32gui.EnumChildWindows(hwnd, _child, None)
    except Exception:
        pass
    for cpid in child_pids - {pid}:
        try:
            if process_matches(app_lower, psutil.Process(cpid).name()):
                return True
        except Exception:
            pass
    title = win32gui.GetWindowText(hwnd).lower()
    return bool(app_lower) and re.search(rf"\b{re.escape(app_lower)}\b", title) is not None


# ============================================================
# THE NAME AN APP WAS OPENED UNDER
# ============================================================
# open_app may be given a short name or an AppID ("calc"), start the Start
# menu entry it stands for ("Calculator") and see that app's window. Every
# later check of the given name (the verifier, "is it in front", switch_app)
# must then look for the app that was really opened: Api._opened_names keeps
# {given name: name whose window was seen} for the session.

# Title: the app name whose window a given name opened, else the name itself
def opened_app_name(api, name):
    name = str(name or "").lower().strip()
    names = getattr(api, "_opened_names", None)
    return names.get(name, name) if isinstance(names, dict) else name


# ============================================================
# UWP FRAME APPS
# ============================================================

def _uwp_frame_apps():
    """Tracked apps that have a visible Store/UWP frame window. The process
    scan misses a frame whose app process is suspended or already gone, yet
    the window is on screen (a leftover Calculator)."""
    import win32gui

    frames = []

    def _cb(h, _):
        if (win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h).strip()
                and win32gui.GetClassName(h) == "ApplicationFrameWindow"):
            frames.append(h)
        return True

    win32gui.EnumWindows(_cb, None)
    found = []
    for h in frames:
        for app in TRACKED_APPS:
            try:
                if app not in found and window_belongs_to(h, app):
                    found.append(app)
            except Exception:
                pass
    return found


# ============================================================
# VISIBLE WINDOW PROCESSES
# ============================================================

def _visible_window_pids():
    """PIDs owning a visible, titled top-level window. UWP apps (Calculator)
    draw inside ApplicationFrameHost, so its child windows' PIDs count too."""
    import win32gui
    import win32process

    pids, frame_hosts = set(), []

    def _cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h).strip():
            _, pid = win32process.GetWindowThreadProcessId(h)
            pids.add(pid)
            if win32gui.GetClassName(h) == "ApplicationFrameWindow":
                frame_hosts.append(h)
        return True

    win32gui.EnumWindows(_cb, None)
    for h in frame_hosts:
        def _child(c, _):
            pids.add(win32process.GetWindowThreadProcessId(c)[1])
            return True
        try:
            win32gui.EnumChildWindows(h, _child, None)
        except Exception:
            pass
    return pids


# ============================================================
# WINDOW EVENTS
# ============================================================

# Real window events instead of guessing (MISTAI_WINDOW_EVENTS, default on;
# for tests and rollback only). LiveStateTracker owns one WinEventHook: a
# daemon thread that installs SetWinEventHook out of context and runs its own
# message loop, so callbacks arrive on that thread. They are filtered to
# top-level windows and copied into WindowEvents (foreground hwnd + pid, a
# ring of recent events with timestamps, a sequence number). No titles, text
# or pixels are kept; logs carry numbers and labels only.
#
# Everything that uses it (core/screen.py WindowWatch: settles, the screen
# cache reuse, the accessibility-text cache) asks healthy() first and falls
# back to today's fixed waits and reads when the hook is not installed, its
# thread died, no event ever arrived, or the 1 s poll sees a foreground the
# hook never reported on two polls with no foreground event between them
# (events stopped arriving; never declared by time passing alone, cleared
# only by a new foreground event the poll agrees with).

# ============================================================
# WINDOW EVENT SETTINGS
# ============================================================

EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_DESTROY = 0x8001
EVENT_OBJECT_SHOW = 0x8002
EVENT_OBJECT_HIDE = 0x8003
EVENT_OBJECT_NAMECHANGE = 0x800C
WINEVENT_OUTOFCONTEXT = 0x0000
OBJID_WINDOW = 0
CHILDID_SELF = 0
GA_ROOT = 2
WM_QUIT = 0x0012
WINDOW_EVENT_KINDS = {
    EVENT_SYSTEM_FOREGROUND: "foreground", EVENT_OBJECT_CREATE: "create",
    EVENT_OBJECT_DESTROY: "destroy", EVENT_OBJECT_SHOW: "show", EVENT_OBJECT_HIDE: "hide",
    EVENT_OBJECT_NAMECHANGE: "name",
}
WINDOW_EVENT_RANGES = ((EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND),
                       (EVENT_OBJECT_CREATE, EVENT_OBJECT_HIDE),
                       (EVENT_OBJECT_NAMECHANGE, EVENT_OBJECT_NAMECHANGE))
EVENT_RING = 64
QUIET_S = 0.15            # no relevant event for this long = quiet
WAIT_POLL_S = 0.05        # wait_for re-checks its condition at least this often
STALE_POLLS = 2           # polls in a row, with no foreground event between them, on
                          # a foreground the hook never reported
WATCH_STATE_LOGS = 5      # stopped/again transitions logged per session (then silent)
TOP_LEVEL_MEMORY = 4096   # top-level hwnds remembered so their destroy counts


# ============================================================
# WINDOW EVENT STATE
# ============================================================

class WindowEvents:
    """Thread-safe window state fed by the hook (or by tests). Events from
    MistAI's own process are kept but are not "relevant": the orb, its panels
    and the caption window never count as the desktop changing."""

    def __init__(self, clock=time.monotonic, own_pid=None):
        self._cv = threading.Condition()
        self._clock = clock
        self._own_pid = os.getpid() if own_pid is None else own_pid
        self.ring = deque(maxlen=EVENT_RING)   # (time, kind, hwnd, pid)
        self.seq = 0                 # every event
        self.relevant_seq = 0        # events from other processes
        self.last_relevant_at = None
        self.foreground = (0, 0)     # (hwnd, pid) from the last foreground event
        self.seen = 0
        self.installed = False
        self.alive = lambda: False   # the hook thread is running (set by the hook)
        self.stale = False           # events stopped arriving (the poll disagrees)
        self._mismatch = (0, 0, -1)  # (polled hwnd, polls in a row, foreground_seq then)
        self.foreground_seq = 0      # foreground events so far
        self.last_event_at = None    # any event (own process too)
        self._stale_seq = -1         # foreground_seq when stale was declared
        self._state_logs = 0
        self._names = {}             # pid -> process name, looked up lazily
        self._logged = set()
        self.listener = None         # called (fast) on a foreground event

    # -- feeding ------------------------------------------------------------------

    def record(self, kind, hwnd, pid):
        now = self._clock()
        with self._cv:
            self.seq += 1
            self.seen += 1
            self.ring.append((now, kind, int(hwnd or 0), int(pid or 0)))
            self.last_event_at = now
            if kind == "foreground":
                self.foreground = (int(hwnd or 0), int(pid or 0))
                self.foreground_seq += 1
            if pid != self._own_pid:
                self.relevant_seq += 1
                self.last_relevant_at = now
            self._cv.notify_all()
        if kind == "foreground" and self.listener is not None:
            try:
                self.listener()
            except Exception:
                pass

    def check_poll(self, polled_hwnd, polled_pid=None):
        """The 1 s poll's foreground, cross-checked against the hook. Never
        time-based: a quiet desktop (no foreground change) always agrees.
        Stale ("events stopped arriving") only when the poll sees the
        foreground on a window the hook never reported, on STALE_POLLS polls
        in a row with NO foreground event between them (the hook demonstrably
        missed a change; an event that arrives, even naming another hwnd,
        restarts the count). Cleared only when the poll agrees AND a
        foreground event arrived since it was declared (the hook is live
        again), so agreeing by chance (the user going back to the last
        reported window) does not flap. Transitions log numbers and labels."""
        polled_hwnd = int(polled_hwnd or 0)
        if not polled_hwnd or not self.installed:
            return
        line = ""
        with self._cv:
            now = self._clock()
            if polled_hwnd == self.foreground[0]:
                self._mismatch = (0, 0, -1)
                if self.stale and self.foreground_seq != self._stale_seq:
                    self.stale = False
                    line = "[WindowWatch] window events arriving again"
            else:
                prev, n, seq = self._mismatch
                same = prev == polled_hwnd and seq == self.foreground_seq
                n = n + 1 if same else 1
                self._mismatch = (polled_hwnd, n, self.foreground_seq)
                if n >= STALE_POLLS and not self.stale:
                    self.stale = True
                    self._stale_seq = self.foreground_seq
                    since = (f"{now - self.last_event_at:.1f}s" if self.last_event_at is not None
                             else "never")
                    what = ("another window of the same process"
                            if polled_pid and int(polled_pid) == self.foreground[1]
                            else "another process" if polled_pid else "another window")
                    line = ("[WindowWatch] window events stopped arriving -- fixed waits "
                            f"(last event {since} ago; poll saw the foreground move to {what} "
                            f"with no event, {n} polls)")
            if line:
                self._state_logs += 1
                if self._state_logs > WATCH_STATE_LOGS:
                    line = ""
        if line:
            print(line)

    def _log_once(self, key, line):
        if key not in self._logged:
            self._logged.add(key)
            print(line)

    # -- reading ------------------------------------------------------------------

    def healthy(self):
        """Usable for early returns and reuse: installed, thread alive, at
        least one event seen and not stale. Logs once when the thread died."""
        if not self.installed:
            return False
        try:
            alive = bool(self.alive())
        except Exception:
            alive = False
        if not alive:
            self._log_once("dead", "[WindowWatch] window event thread stopped -- fixed waits")
            return False
        return self.seen > 0 and not self.stale

    def quiet_for(self, period=QUIET_S):
        """No relevant event for ``period`` seconds."""
        with self._cv:
            last = self.last_relevant_at
        return last is None or self._clock() - last >= period

    def mark(self):
        """The relevant-event sequence now (compare with changed_since)."""
        with self._cv:
            return self.relevant_seq

    def changed_since(self, mark):
        with self._cv:
            return self.relevant_seq != mark

    def foreground_changed(self, from_hwnd):
        """A wait_for condition: the hook reported another foreground window."""
        return lambda: self.foreground[0] not in (0, int(from_hwnd or 0))

    def quiet(self, period=QUIET_S):
        """A wait_for condition: no relevant event for ``period`` seconds."""
        return lambda: self.quiet_for(period)

    def process_name(self, pid):
        """A process's name (cached per pid; looked up on demand only)."""
        pid = int(pid or 0)
        if pid not in self._names:
            try:
                self._names[pid] = psutil.Process(pid).name().lower().replace(".exe", "")
            except Exception:
                return ""
            if len(self._names) > 512:
                self._names.clear()
        return self._names.get(pid, "")

    def window_exists(self, title=None, process=None):
        """A wait_for condition: a visible top-level window whose title
        contains ``title`` (case-insensitive) or whose process matches
        ``process`` exists. Titles are compared in memory, never logged."""
        want = str(title or "").lower()

        def check():
            try:
                import win32gui
                import win32process
            except Exception:
                return False
            found = []

            def visit(h, _):
                if found or not win32gui.IsWindowVisible(h):
                    return True
                if want and want in win32gui.GetWindowText(h).lower():
                    found.append(h)
                elif process:
                    pid = win32process.GetWindowThreadProcessId(h)[1]
                    if process_matches(process, self.process_name(pid)):
                        found.append(h)
                return True

            try:
                win32gui.EnumWindows(visit, None)
            except Exception:
                pass
            return bool(found)

        return check

    def wait_for(self, condition, timeout, poll=WAIT_POLL_S):
        """Wait until ``condition()`` is true (re-checked on every event and at
        least every ``poll`` s) or ``timeout`` s passed. True when it held."""
        deadline = self._clock() + max(0.0, float(timeout))
        while True:
            with self._cv:
                seen = self.seq
            try:
                if condition():
                    return True
            except Exception:
                pass
            left = deadline - self._clock()
            if left <= 0:
                return False
            with self._cv:
                if self.seq == seen:
                    self._cv.wait(min(poll, left))


# ============================================================
# WINEVENT HOOK
# ============================================================

class WinEventHook:
    """SetWinEventHook out of context on its own daemon thread with a
    GetMessage loop (the callbacks run there). start() waits briefly for the
    install; a failure is logged once and leaves WindowEvents uninstalled, so
    every user falls back to the fixed waits. stop() posts WM_QUIT; the
    daemon thread never blocks app exit."""

    def __init__(self, state, start_timeout=1.0):
        self.state = state
        self._start_timeout = start_timeout
        self._ready = threading.Event()
        self._thread = None
        self._tid = 0
        self._proc = None            # the ctypes callback; must outlive the hooks
        self._top = set()            # top-level hwnds seen (so their destroy counts)
        self._user32 = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="WindowEvents")
        self.state.alive = lambda: bool(self._thread and self._thread.is_alive())
        try:
            self._thread.start()
        except Exception as e:
            print(f"[WindowWatch] window events unavailable ({type(e).__name__}) -- fixed waits")
            return False
        self._ready.wait(self._start_timeout)
        return self.state.installed

    def _api(self):
        from ctypes import wintypes

        u = ctypes.WinDLL("user32", use_last_error=True)
        proc_t = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                    wintypes.LONG, wintypes.LONG, wintypes.DWORD,
                                    wintypes.DWORD)
        u.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                      proc_t, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
        u.SetWinEventHook.restype = wintypes.HANDLE
        u.UnhookWinEvent.argtypes = [wintypes.HANDLE]
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                  wintypes.UINT, wintypes.UINT]
        u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                         wintypes.LPARAM]
        u.GetForegroundWindow.restype = wintypes.HWND
        return u, proc_t

    def _run(self):
        from ctypes import wintypes

        hooks = []
        try:
            u, proc_t = self._api()
            self._user32 = u
            self._proc = proc_t(self._callback)
            for lo, hi in WINDOW_EVENT_RANGES:
                h = u.SetWinEventHook(lo, hi, None, self._proc, 0, 0, WINEVENT_OUTOFCONTEXT)
                if not h:
                    code = ctypes.get_last_error()
                    for x in hooks:
                        u.UnhookWinEvent(x)
                    print(f"[WindowWatch] window events unavailable (hook install failed, "
                          f"error {code}) -- fixed waits")
                    return
                hooks.append(h)
            self._tid = ctypes.WinDLL("kernel32").GetCurrentThreadId()
            fg = u.GetForegroundWindow() or 0
            pid = wintypes.DWORD(0)
            if fg:
                u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            with self.state._cv:
                self.state.foreground = (int(fg), int(pid.value))
            self.state.installed = True
            print(f"[WindowWatch] window events on ({len(hooks)} hooks)")
            self._ready.set()
            msg = wintypes.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as e:
            print(f"[WindowWatch] window events unavailable ({type(e).__name__}) -- fixed waits")
        finally:
            self.state.installed = False         # the loop ended: fixed waits from now
            try:
                for h in hooks:
                    self._user32.UnhookWinEvent(h)
            except Exception:
                pass
            self._ready.set()

    def _callback(self, _hook, event, hwnd, id_object, id_child, _thread, _ms):
        """On the hook thread, per event: integer filters first, then copy
        (kind, hwnd, pid) into WindowEvents. Never raises, never logs."""
        try:
            if id_object != OBJID_WINDOW or id_child != CHILDID_SELF or not hwnd:
                return
            kind = WINDOW_EVENT_KINDS.get(event)
            if kind is None:
                return
            u = self._user32
            if kind == "foreground":                 # the top-level window, as polled
                hwnd = u.GetAncestor(hwnd, GA_ROOT) or hwnd
            if kind == "destroy":                    # a destroyed window has no ancestor
                if hwnd not in self._top:
                    return
                self._top.discard(hwnd)
            elif kind != "foreground" and u.GetAncestor(hwnd, GA_ROOT) != hwnd:
                return
            else:
                if len(self._top) > TOP_LEVEL_MEMORY:
                    self._top.clear()
                self._top.add(hwnd)
            from ctypes import wintypes

            pid = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            self.state.record(kind, hwnd, pid.value)
        except Exception:
            pass

    def stop(self):
        try:
            if self._tid and self._user32 is not None:
                self._user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        except Exception:
            pass


# ============================================================
# PLAYWRIGHT BROWSER WINDOW
# ============================================================

# MistAI's dedicated browser is Playwright's Firefox, run from its own folder.
PLAYWRIGHT_PATH_HINTS = ("ms-playwright", ".local-browsers")


def playwright_window():
    """The visible top-level window of MistAI's Playwright Firefox, or None."""
    try:
        import win32gui
        import win32process

        found = []

        def visit(hwnd, _):
            if found or not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
                return True
            try:
                exe = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).exe()
            except Exception:
                return True
            if any(h in exe.lower() for h in PLAYWRIGHT_PATH_HINTS):
                found.append(hwnd)
            return True

        win32gui.EnumWindows(visit, None)
        return found[0] if found else None
    except Exception:
        return None


# ============================================================
# WINDOW SETTLE
# ============================================================

# A settle that ends early only when it is safe: never before ``floor``,
# early only when the expected window is there (``expect``) AND no relevant
# window event arrived for QUIET_S; otherwise the full ``cap`` (today's fixed
# value). No floor, no healthy hook or MISTAI_WINDOW_EVENTS=0: exactly
# time.sleep(cap), as before. One content-free log line per settle.

def settle(watched, cap, floor=None, expect=None, label="quiet", tag="settle", sleep=None):
    """Wait after an action; returns (seconds waited, reason label)."""
    sleep = sleep or time.sleep
    cap = max(0.0, float(cap or 0.0))
    usable = False
    if floor is not None and isinstance(watched, WindowEvents) and floor < cap:
        try:
            usable = window_events_enabled() and watched.healthy()
        except Exception:
            usable = False
    if not usable:
        sleep(cap)
        return cap, "fixed"
    t0 = time.monotonic()
    sleep(floor)

    def ready():
        if expect is not None and not expect():
            return False
        return watched.quiet_for(QUIET_S)

    try:
        early = watched.wait_for(ready, cap - (time.monotonic() - t0))
    except Exception:
        early = False
    waited = time.monotonic() - t0
    if not early:                                    # never less than the cap without a signal
        if waited < cap:
            sleep(cap - waited)
        waited = cap
    reason = label if early else "no early signal"
    print(f"[WindowWatch] {tag} {waited:.2f}s (cap {cap:.2f}s, {reason})")
    return waited, reason


def foreground_is(matches):
    """An ``expect`` for settle: the foreground window satisfies
    ``matches(hwnd)`` (e.g. it belongs to the app that was opened)."""
    def check():
        try:
            import win32gui

            hwnd = win32gui.GetForegroundWindow()
            return bool(hwnd) and bool(matches(hwnd))
        except Exception:
            return False

    return check


def foreground_exists():
    """An ``expect`` for settle: some window is in front."""
    return foreground_is(lambda hwnd: True)


def browser_window_present():
    """An ``expect`` for settle: MistAI's Playwright Firefox window is
    visible (looked up once per settle, then only re-validated)."""
    box = {}

    def check():
        try:
            import win32gui

            if "hwnd" not in box:
                box["hwnd"] = playwright_window() or 0
            return bool(box["hwnd"]) and bool(win32gui.IsWindowVisible(box["hwnd"]))
        except Exception:
            return False

    return check


# ============================================================
# LIVE STATE TRACKER
# ============================================================

class LiveStateTracker:
    def __init__(self):
        self._state = {
            "foreground_window": "Unknown",
            "all_windows": [],
            "running_processes": {},
            "open_apps": [],
            "clipboard": "",
            "screen_resolution": pyautogui.size(),
            "cpu_percent": 0.0,
            "ram_percent": 0.0,
            "last_updated": 0,
        }
        self._lock = threading.Lock()
        self._running = True
        # Window events (WINDOW EVENTS): a foreground change re-polls at once
        # instead of up to 1 s later; the poll cross-checks the hook.
        self._kick = threading.Event()
        self.window_events = WindowEvents()
        self._hook = None
        if window_events_enabled():
            self.window_events.listener = self._kick.set
            self._hook = WinEventHook(self.window_events)
            self._hook.start()
        else:
            print("[WindowWatch] window events off (MISTAI_WINDOW_EVENTS=0) -- fixed waits")
        t = threading.Thread(target=self._loop, daemon=True, name="LiveStateTracker")
        t.start()
        time.sleep(1.2)
        print("[LiveStateTracker] Running")

    POLL_S = 1.0
    MIN_POLL_S = 0.2          # a burst of foreground events re-polls at most this often

    def _loop(self):
        while self._running:
            t0 = time.monotonic()
            try:
                self._update()
            except Exception as e:
                print(f"[LiveState] {log_error(e)}")
            self._kick.wait(self.POLL_S)
            self._kick.clear()
            spent = time.monotonic() - t0
            if spent < self.MIN_POLL_S:
                time.sleep(self.MIN_POLL_S - spent)

    def _update(self):
        s = {}
        try:
            import win32gui
            fg = win32gui.GetForegroundWindow()
            # For reading: MistAI's own windows (overlays, orb, main window)
            # are never "the window in front"; the one below them is.
            hwnd, title, own_in_front = foreground_for_reading()
            title = never_read_label(hwnd) or title      # a never-read app's title is never kept
            s["foreground_hwnd"] = hwnd
            s["foreground_window"] = title or "Unknown"
            s["own_window_in_front"] = own_in_front
            watched = getattr(self, "window_events", None)
            if watched is not None:
                try:
                    import win32process

                    fg_pid = win32process.GetWindowThreadProcessId(fg)[1] if fg else None
                except Exception:
                    fg_pid = None
                watched.check_poll(fg, fg_pid)  # did the hook see this foreground? (the real one)
            wins = []

            def _cb(h, _):
                if win32gui.IsWindowVisible(h):
                    t = win32gui.GetWindowText(h).strip()
                    if t and len(t) > 1:
                        t = never_read_label(h) or t
                    if t and len(t) > 1 and t not in wins:
                        wins.append(t)

            win32gui.EnumWindows(_cb, None)
            s["all_windows"] = wins[:40]
        except Exception:
            s["foreground_window"] = "Unknown"
            s["all_windows"] = []

        procs, apps, windowed = {}, [], set()
        try:
            visible = _visible_window_pids()
        except Exception:
            visible = None  # unknown: don't mark anything as background
        try:
            for p in psutil.process_iter(["name", "pid"]):
                n = (p.info["name"] or "").lower().replace(".exe", "")
                if is_self_process(n, p.info["pid"]):
                    continue
                if normalize_process_name(n) in TRACKED_PROCESS_NAMES:
                    procs[n] = p.info["pid"]
                    if n not in apps:
                        apps.append(n)
                    if visible is None or p.info["pid"] in visible:
                        windowed.add(n)
        except Exception:
            pass
        try:
            for app in _uwp_frame_apps():
                if not any(process_matches(app, a) for a in apps):
                    apps.append(app)
                windowed.update(a for a in apps if process_matches(app, a))
        except Exception:
            pass
        s["running_processes"] = procs
        s["open_apps"] = apps[:20]
        s["background_apps"] = [a for a in s["open_apps"] if a not in windowed]

        # Opens the clipboard only when its sequence number changed. No
        # PowerShell fallback: Get-Clipboard opens it too and only adds contention.
        s["clipboard"] = clipboard.peek_text(300)

        try:
            s["cpu_percent"] = psutil.cpu_percent(interval=None)
            s["ram_percent"] = psutil.virtual_memory().percent
        except Exception:
            s["cpu_percent"] = 0.0
            s["ram_percent"] = 0.0
        s["screen_resolution"] = pyautogui.size()
        s["last_updated"] = time.time()
        with self._lock:
            self._state.update(s)

    def refresh(self):
        """Re-read now instead of waiting for the next 1s poll, so a phase
        never starts from an Open apps list that still shows a closed app."""
        try:
            self._update()
        except Exception as e:
            print(f"[LiveState] refresh failed: {log_error(e)}")

    @property
    def snapshot(self):
        with self._lock:
            return dict(self._state)

    def stop(self):
        self._running = False
        hook = getattr(self, "_hook", None)
        if hook is not None:
            hook.stop()


# ============================================================
# WATCHERS
# ============================================================

# core/watchers.py — event SOURCES that feed the EventBus (design doc #4).
#
# StateWatcher: diffs LiveStateTracker snapshots into events. This is a
# deliberate bridge, not a cheat: LiveStateTracker already polls and works,
# so consumers become event-driven TODAY, and this one source can later be
# swapped for real Win32 hooks (SetWinEventHook, WM_CLIPBOARDUPDATE) without
# touching a single subscriber. That's the whole point of the bus.
#
# FileWatcher: real (non-polling) filesystem events via watchdog. It watches
# the user's Downloads folder by default (for DownloadCompleted) and
# auto-watches any project root the Workspace announces via ProjectSet.
#
# Both are import-guarded in the codebase's usual defensive style: a missing
# optional dependency disables only that watcher.

# ============================================================
# OPTIONAL FILE WATCHING LIBRARY
# ============================================================

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
    WATCHDOG_AVAILABLE = True
except ImportError:
    WATCHDOG_AVAILABLE = False
    FileSystemEventHandler = object  # fallback base class

_PARTIAL_SUFFIXES = (".part", ".crdownload", ".tmp", ".download", ".partial")


# ============================================================
# STATE WATCHER
# ============================================================

class StateWatcher:
    """Diffs LiveStateTracker.snapshot every `interval` seconds and publishes
    WindowFocused / WindowOpened / WindowClosed / ProcessStarted /
    ProcessExited / ClipboardChanged. First pass only primes state (no
    event storm at boot)."""

    def __init__(self, bus, live_state, interval=0.75):
        self.bus = bus
        self.live = live_state
        self.interval = interval
        self._prev = None
        self._running = True
        threading.Thread(target=self._loop, daemon=True, name="StateWatcher").start()
        print("[StateWatcher] Running")

    def _loop(self):
        while self._running:
            try:
                self._diff(self.live.snapshot)
            except Exception as e:
                print(f"[StateWatcher] {log_error(e)}")
            # With window events: wake as soon as a relevant window event
            # arrives (still at most every interval), else sleep as before.
            watched = getattr(self.live, "window_events", None)
            if watched is not None and watched.healthy():
                mark = watched.mark()
                watched.wait_for(lambda: watched.changed_since(mark), self.interval)
                time.sleep(0.1)                 # let the tracker's re-poll land first
            else:
                time.sleep(self.interval)

    def _diff(self, snap):
        if self._prev is None:
            self._prev = {
                "fw": snap.get("foreground_window", ""),
                "windows": set(snap.get("all_windows", [])),
                "apps": set(snap.get("open_apps", [])),
                "clip": snap.get("clipboard", ""),
            }
            return

        prev = self._prev
        fw = snap.get("foreground_window", "")
        if fw and fw != prev["fw"]:
            self.bus.publish(events.WINDOW_FOCUSED,
                             {"title": fw, "previous": prev["fw"],
                              "hwnd": snap.get("foreground_hwnd") or 0}, "StateWatcher")
            prev["fw"] = fw

        windows = set(snap.get("all_windows", []))
        for t in windows - prev["windows"]:
            self.bus.publish(events.WINDOW_OPENED, {"title": t}, "StateWatcher")
        for t in prev["windows"] - windows:
            self.bus.publish(events.WINDOW_CLOSED, {"title": t}, "StateWatcher")
        prev["windows"] = windows
        # Note: a window retitling itself shows up as CLOSED(old)+OPENED(new).
        # Subscribers that care can correlate on timestamps.

        apps = set(snap.get("open_apps", []))
        for a in apps - prev["apps"]:
            self.bus.publish(events.PROCESS_STARTED, {"app": a}, "StateWatcher")
        for a in prev["apps"] - apps:
            self.bus.publish(events.PROCESS_EXITED, {"app": a}, "StateWatcher")
        prev["apps"] = apps

        clip = snap.get("clipboard", "")
        if clip != prev["clip"]:
            self.bus.publish(events.CLIPBOARD_CHANGED,
                             {"preview": clip[:80]}, "StateWatcher")
            prev["clip"] = clip

    def stop(self):
        self._running = False


# ============================================================
# FILE EVENT HANDLER
# ============================================================

if WATCHDOG_AVAILABLE:

    class _FSHandler(FileSystemEventHandler):
        """Translates watchdog callbacks into bus events, with a per-path
        debounce on 'modified' (editors and browsers spam writes)."""

        def __init__(self, bus, downloads_dir):
            self.bus = bus
            self.downloads_dir = (downloads_dir or "").lower()
            self._last_mod = {}   # path -> ts
            self._mod_debounce = 1.0

        def _is_partial(self, path):
            return path.lower().endswith(_PARTIAL_SUFFIXES)

        def _in_downloads(self, path):
            return bool(self.downloads_dir) and path.lower().startswith(self.downloads_dir)

        def on_created(self, event):
            if event.is_directory or self._is_partial(event.src_path):
                return
            self.bus.publish(events.FILE_CREATED, {"path": event.src_path}, "FileWatcher")
            if self._in_downloads(event.src_path):
                self.bus.publish(events.DOWNLOAD_COMPLETED, {"path": event.src_path}, "FileWatcher")

        def on_moved(self, event):
            # Browsers finish downloads as a rename: file.part -> file.ext
            if event.is_directory:
                return
            dest = getattr(event, "dest_path", "") or ""
            if dest and not self._is_partial(dest):
                self.bus.publish(events.FILE_CREATED, {"path": dest}, "FileWatcher")
                if self._in_downloads(dest) and self._is_partial(event.src_path):
                    self.bus.publish(events.DOWNLOAD_COMPLETED, {"path": dest}, "FileWatcher")

        def on_modified(self, event):
            if event.is_directory or self._is_partial(event.src_path):
                return
            if self._in_downloads(event.src_path):
                return  # in-progress downloads modify constantly; ignore
            now = time.time()
            if now - self._last_mod.get(event.src_path, 0) < self._mod_debounce:
                return
            self._last_mod[event.src_path] = now
            self.bus.publish(events.FILE_MODIFIED, {"path": event.src_path}, "FileWatcher")

        def on_deleted(self, event):
            if event.is_directory:
                return
            self.bus.publish(events.FILE_DELETED, {"path": event.src_path}, "FileWatcher")


# ============================================================
# FILE WATCHER
# ============================================================

class FileWatcher:
    """Watches directories and publishes FileCreated/Modified/Deleted and
    DownloadCompleted. Subscribes to ProjectSet so any project root the
    Workspace announces gets watched automatically -- the watcher itself is
    a bus subscriber, same as everything else."""

    def __init__(self, bus, watch_downloads=True):
        self.bus = bus
        self.available = WATCHDOG_AVAILABLE
        self._watched = set()
        self._observer = None
        if not self.available:
            print("[FileWatcher] watchdog not installed -- file events disabled")
            return

        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        self._handler = _FSHandler(bus, downloads if watch_downloads else "")
        self._observer = Observer()
        self._observer.daemon = True
        if watch_downloads and os.path.isdir(downloads):
            self.watch(downloads)
        self._observer.start()
        bus.subscribe(events.PROJECT_SET, self._on_project_set)
        print("[FileWatcher] Running")

    def _on_project_set(self, ev):
        root = ev.data.get("root")
        if root:
            self.watch(root)

    def watch(self, path):
        if not self.available or not path:
            return False
        path = os.path.abspath(path)
        if not os.path.isdir(path) or path in self._watched:
            return False
        try:
            self._observer.schedule(self._handler, path, recursive=True)
            self._watched.add(path)
            print(f"[FileWatcher] Watching {log_text(path)}")
            return True
        except Exception as e:
            print(f"[FileWatcher] Could not watch {log_text(path)}: "
                  f"{e if verbose_logs() else type(e).__name__}")
            return False

    def stop(self):
        if self._observer:
            try:
                self._observer.stop()
            except Exception:
                pass


# ============================================================
# WINDOW IN FRONT FOR READING
# ============================================================

# What "the window in front" means for searching and reading (the snapshot's
# foreground title, UIA searches, screen text, screen-change identity): the
# foreground window, unless it is one of MistAI's own (this process: the main
# window, a Tk overlay, the orb, a panel) -- then the first visible, titled,
# non-tool window of another process below it in z-order, i.e. the window the
# user or the agent was working in. Input guards do NOT use this: keys go to
# the real foreground, so they keep refusing when MistAI itself is in front.
GW_HWNDNEXT = 2
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
Z_ORDER_LIMIT = 512


def _window_pid(win32gui, win32process, hwnd):
    try:
        return win32process.GetWindowThreadProcessId(hwnd)[1]
    except Exception:
        return None


def foreground_for_reading(own_pid=None):
    """(hwnd, title, own_in_front) -- see above. own_in_front: the real
    foreground was MistAI's. Falls back to the raw foreground when anything
    can't be read; (0, "", False) when there is none."""
    own = os.getpid() if own_pid is None else own_pid
    try:
        import win32gui
        import win32process

        fg = win32gui.GetForegroundWindow()
    except Exception:
        return 0, "", False
    if not fg:
        return 0, "", False
    if _window_pid(win32gui, win32process, fg) != own:
        return fg, win32gui.GetWindowText(fg), False
    h = fg
    try:
        for _ in range(Z_ORDER_LIMIT):
            h = win32gui.GetWindow(h, GW_HWNDNEXT)
            if not h:
                break
            if not win32gui.IsWindowVisible(h) or win32gui.IsIconic(h):
                continue
            if _window_pid(win32gui, win32process, h) in (own, None):
                continue
            if win32gui.GetWindowLong(h, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
                continue
            title = win32gui.GetWindowText(h)
            if title.strip():
                return h, title, True
    except Exception:
        pass
    return 0, "", True


# ============================================================
# TALK SHORTCUT HOTKEY
# ============================================================
# The Talk shortcut (Settings > Voice & Listening, config TALK SHORTCUT):
# Windows RegisterHotKey on this class's own thread, which owns the hotkey
# and runs a message loop for WM_HOTKEY. No keyboard hook: Windows tells this
# thread only about that one combination, nothing else that is typed, and it
# never touches the foreground window or focus. MOD_NOREPEAT drops held-key
# auto-repeat; PRESS_GAP_S drops anything that still arrives too close.
# Changes are posted to the thread (RegisterHotKey must run there) and
# answered through an Event. user32/kernel32 are injectable for tests; the
# Win32 work itself is in _apply / _dispatch, callable without a thread.

WM_HOTKEY = 0x0312
WM_TALK_SET = 0x8001            # WM_APP + 1: apply self._request on the thread
TALK_HOTKEY_ID = 0x4D49         # "MI"
ERROR_HOTKEY_ALREADY_REGISTERED = 1409


class TalkHotkey:
    PRESS_GAP_S = 0.35
    START_WAIT_S = 2.0

    def __init__(self, on_press, user32=None, kernel32=None, clock=time.monotonic):
        self._on_press = on_press
        self._u = user32
        self._k = kernel32
        self._clock = clock
        self._thread = None
        self._tid = 0
        self._ready = threading.Event()
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._request = None            # (mods, vk) or None = unregister
        self._result = (False, 0)
        self.current = None             # (mods, vk) registered now, else None
        self._last_press = None

    def _win32(self):
        if self._u is None:
            from ctypes import wintypes

            u = ctypes.WinDLL("user32", use_last_error=True)
            u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            u.RegisterHotKey.restype = wintypes.BOOL
            u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            u.UnregisterHotKey.restype = wintypes.BOOL
            u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                      wintypes.UINT, wintypes.UINT]
            u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                       wintypes.UINT, wintypes.UINT, wintypes.UINT]
            u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                             wintypes.LPARAM]
            self._u = u
        if self._k is None:
            self._k = ctypes.WinDLL("kernel32")
        return self._u

    def _last_error(self):
        getter = getattr(self._u, "last_error", None)    # test stand-ins report here
        return getter() if callable(getter) else ctypes.get_last_error()

    def _apply(self, request):
        """On the hotkey thread: register ``request`` (mods, vk) in place of
        the current one, or unregister (None). A failed registration puts the
        previous one back. Returns (ok, Win32 error code)."""
        from .config import MOD_NOREPEAT

        u = self._u
        old = self.current
        if old is not None:
            u.UnregisterHotKey(None, TALK_HOTKEY_ID)
            self.current = None
        if request is None:
            return True, 0
        mods, vk = request
        if u.RegisterHotKey(None, TALK_HOTKEY_ID, mods | MOD_NOREPEAT, vk):
            self.current = request
            return True, 0
        code = self._last_error()
        if old is not None and u.RegisterHotKey(None, TALK_HOTKEY_ID, old[0] | MOD_NOREPEAT, old[1]):
            self.current = old
        return False, code

    def _dispatch(self, message, wparam):
        """One message on the hotkey thread. True when it was ours."""
        if message == WM_HOTKEY and wparam == TALK_HOTKEY_ID:
            now = self._clock()
            if self._last_press is not None and now - self._last_press < self.PRESS_GAP_S:
                return True                             # auto-repeat / bounce: ignored
            self._last_press = now
            try:
                self._on_press()
            except Exception as e:
                print(f"[TalkShortcut] press failed ({type(e).__name__})")
            return True
        if message == WM_TALK_SET:
            self._result = self._apply(self._request)
            self._done.set()
            return True
        return False

    def _run(self):
        from ctypes import wintypes

        try:
            u = self._win32()
            msg = wintypes.MSG()
            u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # creates this thread's queue
            self._tid = self._k.GetCurrentThreadId()
        except Exception as e:
            print(f"[TalkShortcut] unavailable ({type(e).__name__})")
            self._ready.set()
            return
        self._ready.set()
        try:
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self._dispatch(msg.message, msg.wParam)
        except Exception as e:
            print(f"[TalkShortcut] message loop ended ({type(e).__name__})")
        finally:
            try:
                if self.current is not None:
                    u.UnregisterHotKey(None, TALK_HOTKEY_ID)
            except Exception:
                pass
            self.current = None
            self._tid = 0

    def _ensure_thread(self):
        if self._thread is not None and self._thread.is_alive() and self._tid:
            return True
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="TalkShortcut")
        self._thread.start()
        self._ready.wait(self.START_WAIT_S)
        return bool(self._tid)

    def set(self, request):
        """Register (mods, vk), or None to unregister, on the hotkey thread.
        (ok, Win32 error code); (False, -1) when the thread could not start
        or did not answer."""
        with self._lock:
            if request is None and (self._thread is None or not self._tid):
                self.current = None
                return True, 0
            if not self._ensure_thread():
                return False, -1
            self._request = request
            self._done.clear()
            if not self._u.PostThreadMessageW(self._tid, WM_TALK_SET, 0, 0):
                return False, -1
            if not self._done.wait(self.START_WAIT_S):
                return False, -1
            return self._result

    def stop(self):
        """Unregister and end the thread (exit)."""
        try:
            if self._tid and self._u is not None:
                self._u.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        except Exception:
            pass


# ============================================================
# JOB RUNNER
# ============================================================

# Generic background jobs, ONE at a time, on their own daemon thread (the
# reminder checker's pattern: a stop Event and a wake Event). A job is a
# function fn(job) that does its work in steps and calls job.check() (or
# job.sleep(s)) between them: a set cancel event raises JobCancelled there.
# States: queued -> running -> done | failed | cancelled; "interrupted" is a
# job MistAI closed under (stop() at exit leaves its row "running", and the
# next launch turns every such row into "interrupted": Memory
# jobs_mark_interrupted). A second submit while one is queued or running is
# refused with JOB_BUSY_REASON (no queue, like the run gate). The runner
# never touches the agent's run gate (_agent_lock), the agent, the visible
# browser or the task's chat block; the owner delivers results through
# on_finish(job) (Api: notify_user only). Logs ids, kinds, states, seconds.
JOB_STATES = ("queued", "running", "done", "cancelled", "failed", "interrupted")
JOB_ACTIVE_STATES = ("queued", "running")
JOB_TITLE_MAX = 60
JOB_BUSY_REASON = ("A background job is already running. Cancel it first "
                   "(Stop, or Settings > Assistant > Cancel job).")
JOB_STOPPING_REASON = "Mist is closing; no new background job can start."


class JobCancelled(Exception):
    """Raised inside a job by Job.check() / Job.sleep() once it is cancelled."""


class Job:
    """One background job: its id, kind (a code label), short title, the
    function to run, its state and its own cancel event."""

    def __init__(self, job_id, kind, title, fn):
        self.id = job_id
        self.kind = str(kind or "job")
        self.title = title
        self.fn = fn
        self.state = "queued"
        self.cancel_event = threading.Event()
        self.created_at = time.time()
        self.started_at = None
        self.ended_at = None
        self.result = None
        self.error = ""

    # Has a cancel been requested?
    def cancelled(self):
        return self.cancel_event.is_set()

    # Raise JobCancelled when cancelled (call between steps)
    def check(self):
        if self.cancel_event.is_set():
            raise JobCancelled()

    # Wait up to `seconds`; raise JobCancelled as soon as it is cancelled
    def sleep(self, seconds):
        if self.cancel_event.wait(max(0.0, float(seconds))):
            raise JobCancelled()

    # A plain dict for the UI (no function, no result)
    def info(self):
        start = self.started_at or self.created_at
        end = self.ended_at or time.time()
        return {"id": self.id, "kind": self.kind, "title": self.title, "state": self.state,
                "elapsed": round(max(0.0, end - start), 1)}


class JobRunner:
    """Runs at most one Job at a time on a daemon thread. ``store`` (the
    Memory object, optional) gets job_add / job_set_state; ``on_finish(job)``
    is called after done, failed or cancelled (never for a job left
    unfinished at exit)."""

    def __init__(self, store=None, on_finish=None, name="JobRunner"):
        self._store = store
        self._on_finish = on_finish
        self._name = name
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._job = None                 # the newest job (active or finished)
        self._thread = None
        self._exiting = False

    # Start the runner thread (idempotent)
    def start(self):
        t = self._thread
        if t is not None and t.is_alive():
            return t
        self._stop.clear()
        self._exiting = False
        t = threading.Thread(target=self._loop, daemon=True, name=self._name)
        self._thread = t
        t.start()
        return t

    # Submit a job: {"ok", "id", "reason"}; refused while another is active
    def submit(self, kind, title, fn):
        title = " ".join(str(title or "").split())[:JOB_TITLE_MAX] or str(kind or "job")
        with self._lock:
            if self._exiting:
                print("[Job] refused (closing)")
                return {"ok": False, "id": "", "reason": JOB_STOPPING_REASON}
            job = self._job
            if job is not None and job.state in JOB_ACTIVE_STATES:
                print(f"[Job] refused (job {job.id} is {job.state})")
                return {"ok": False, "id": "", "reason": JOB_BUSY_REASON}
            import uuid
            job = Job(uuid.uuid4().hex[:8], kind, title, fn)
            self._job = job
        self._persist("add", job)
        print(f"[Job] {job.id} queued ({job.kind})")
        self.start()
        self._wake.set()
        return {"ok": True, "id": job.id, "reason": ""}

    # Request cancel of the active job (or that id); True when one was asked
    def cancel(self, job_id=None):
        with self._lock:
            job = self._job
            if job is None or job.state not in JOB_ACTIVE_STATES:
                return False
            if job_id and str(job_id) != job.id:
                return False
            job.cancel_event.set()
        print(f"[Job] {job.id} cancel requested")
        self._wake.set()
        return True

    # The active job's info dict, or None
    def current(self):
        with self._lock:
            job = self._job
            return job.info() if job is not None and job.state in JOB_ACTIVE_STATES else None

    # The active Job itself, or None
    def active(self):
        with self._lock:
            job = self._job
            return job if job is not None and job.state in JOB_ACTIVE_STATES else None

    # Is a job queued or running?
    def busy(self):
        return self.current() is not None

    # Exit: cancel the active job, stop the thread, wait briefly
    def stop(self, timeout=2.0):
        """The active job is cancelled; one that ends within ``timeout`` is
        recorded as interrupted in memory, and its row is left "running" so
        the next launch reports it once (a job that does not end in time is
        killed with the process: same row, same report)."""
        with self._lock:
            self._exiting = True
            job = self._job
            active = job is not None and job.state in JOB_ACTIVE_STATES
            if active:
                job.cancel_event.set()
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
        print("[Job] runner stopped" + (f" (job {job.id} left unfinished)" if active else ""))

    # Write the job row (store failures never stop the job)
    def _persist(self, what, job):
        store = self._store
        if store is None:
            return
        try:
            if what == "add":
                store.job_add(job.id, job.kind, job.title, state=job.state,
                              created_at=job.created_at)
            else:
                store.job_set_state(job.id, job.state, started_at=job.started_at,
                                    ended_at=job.ended_at)
        except Exception as e:
            print(f"[Job] row not saved ({type(e).__name__})")

    # The runner thread: wait for a queued job, run it, repeat
    def _loop(self):
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            if self._stop.is_set():
                break
            with self._lock:
                job = self._job
                if job is None or job.state != "queued":
                    continue
            self._run(job)

    # Run one job through its states and hand it to on_finish
    def _run(self, job):
        outcome = "cancelled"
        if not job.cancelled():
            job.state = "running"
            job.started_at = time.time()
            self._persist("state", job)
            print(f"[Job] {job.id} running")
            try:
                job.result = job.fn(job)
                job.check()                      # a cancel during the last step wins
                outcome = "done"
            except JobCancelled:
                outcome = "cancelled"
            except Exception as e:
                outcome = "cancelled" if job.cancelled() else "failed"
                job.error = type(e).__name__
        if self._exiting and outcome == "cancelled":
            with self._lock:
                job.state = "interrupted"        # the row stays "running" (see stop)
                job.ended_at = time.time()
            print(f"[Job] {job.id} interrupted (closing)")
            return
        with self._lock:
            job.state = outcome
            job.ended_at = time.time()
        self._persist("state", job)
        secs = job.ended_at - (job.started_at or job.created_at)
        print(f"[Job] {job.id} {outcome} in {secs:.1f}s"
              + (f" ({job.error})" if outcome == "failed" else ""))
        if self._on_finish is not None:
            try:
                self._on_finish(job)
            except Exception as e:
                print(f"[Job] delivery failed ({type(e).__name__})")


# ============================================================
# TASK PAUSE
# ============================================================
# Per-task pause state (Api._task_pause). Reasons to pause: "talk" (Alt+M or
# Talk pressed: the words are being heard) holds every step; "input" (the user
# used the mouse or keyboard) holds only steps that need them; "browser" (the
# user clicked, scrolled or typed in Mist's own browser after Mist began using
# it) holds only steps in it. tools.step_input names what a step needs. A
# reason stays until the user says something, so it is still there when such a
# step comes. The agent loop asks before each action; what the user said is
# taken once by the loop. Input counts only after Mist's first action of
# the task, never while Mist waits for an answer, and not for INPUT_GRACE_S
# after a start, an answer or a "continue" (the hand leaving the mouse).

INPUT_GRACE_S = 1.5


class TaskPause:
    # Title: no task, nothing pending
    def __init__(self, clock=time.monotonic):
        self._cv = threading.Condition()
        self._clock = clock
        self.reset()

    # Title: a task starts or ends
    def reset(self):
        with self._cv:
            self._reasons = set()
            self._said = []
            self._resumed = False
            self._armed = False
            self._acting = False
            self._browser_used = False
            self.waiting = False        # the loop is waiting with its prompt open
            self._quiet_until = 0.0
            self._cv.notify_all()

    # Title: Mist starts or finishes one action (its own pointer moves are then ignored)
    def acting(self, on, browser=False):
        """browser: the action works in Mist's own browser."""
        with self._cv:
            self._acting = bool(on)
            self._browser_used = self._browser_used or bool(browser)
            if on and not self._armed:
                self._armed = True
                self._quiet_until = max(self._quiet_until, self._clock() + INPUT_GRACE_S)

    # Title: the user just answered Mist: ignore the hand leaving the mouse
    def grace(self):
        with self._cv:
            self._quiet_until = max(self._quiet_until, self._clock() + INPUT_GRACE_S)

    # Title: is there anything left to note about the user's input now?
    def counts_input(self, moving=False):
        """moving: a pointer move, which is ignored while an action runs
        (Mist's own cursor jumps); clicks, the wheel and keys still count.
        Once "input" is noted, only use of Mist's browser is news."""
        noted = "input" in self._reasons and (
            moving or not self._browser_used or "browser" in self._reasons)
        return (self._armed and not noted
                and not (moving and self._acting)
                and self._clock() >= self._quiet_until)

    # Title: the user used the mouse or keyboard (browser: in Mist's own browser)
    def note_input(self, browser=False):
        with self._cv:
            self._reasons.add("input")
            if browser and self._browser_used:
                self._reasons.add("browser")
            self._cv.notify_all()

    # Title: open a pause ("input" | "browser" | "talk")
    def request(self, reason):
        with self._cv:
            self._reasons.add(reason)
            self._cv.notify_all()

    # Title: close one reason without a word from the user
    def drop(self, reason):
        with self._cv:
            self._reasons.discard(reason)
            self._cv.notify_all()

    # Title: the user spoke or typed: a correction, or "" for a plain continue
    def resolve(self, correction=""):
        with self._cv:
            self._reasons.clear()
            self._resumed = True
            if correction:
                self._said.append(str(correction))
            self._quiet_until = max(self._quiet_until, self._clock() + INPUT_GRACE_S)
            self._cv.notify_all()

    # Title: must a step that needs ``need`` (tools.step_input) wait?
    def blocks(self, need=""):
        return "talk" in self._reasons or (bool(need) and need in self._reasons)

    def has(self, reason):
        return reason in self._reasons

    # Title: wait until something changes (or the time is up)
    def wait(self, secs):
        with self._cv:
            if self._reasons:
                self._cv.wait(secs)

    # Title: what the user said since the last look, once
    def take(self, need=""):
        """None (nothing happened), ("continue", "") or ("correct", words).
        A reason that does not hold this step never holds back the words."""
        with self._cv:
            if self.blocks(need) or not self._resumed:
                return None
            said, self._said, self._resumed = self._said, [], False
        return ("correct", " ".join(said)) if said else ("continue", "")


# Title: an Api-like object's pause state, or None (stand-ins in tests)
def task_pause(api):
    ctl = getattr(api, "_task_pause", None)
    return ctl if isinstance(ctl, TaskPause) else None


# ============================================================
# USER INPUT WATCH
# ============================================================
# While a task runs: did the USER touch the mouse or keyboard, and was Esc
# pressed twice? Windows low-level hooks on this class's own thread, there
# only from a task's start to its end (keyboard only while a window is watched). Windows marks input a program sent
# (SendInput, mouse_event, keybd_event: everything Mist sends), so Mist's own
# clicks and typing never count. A key is only ever compared with Esc, the
# modifiers, the volume keys and the Talk shortcut: nothing is kept, logged or
# passed on but "input" (and whether it was in Mist's browser) or "stop". The callbacks return at once (a slow one
# would hold up the whole desktop's input). _key and _mouse hold the rules
# and run without Windows.

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01
WM_KEYDOWN, WM_SYSKEYDOWN, WM_MOUSEMOVE = 0x0100, 0x0104, 0x0200
MOUSE_USE_MESSAGES = frozenset({0x0201, 0x0204, 0x0207, 0x020A, 0x020B, 0x020E})  # presses, wheel
VK_ESCAPE = 0x1B
_VK_MODS = {0x10: 0x4, 0xA0: 0x4, 0xA1: 0x4, 0x11: 0x2, 0xA2: 0x2, 0xA3: 0x2,
            0x12: 0x1, 0xA4: 0x1, 0xA5: 0x1, 0x5B: 0x8, 0x5C: 0x8}   # config's MOD_* flags
_VK_PASSIVE = frozenset({0x14, 0x90, 0x91}) | frozenset(range(0xAD, 0xB8))  # locks, volume, media
ESC_GAP_S = 0.6
MOVE_PX, MOVE_WINDOW_S = 60, 1.0        # a bumped desk is not "using the mouse"


class _KeyEvent(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_ulong), ("scan", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("extra", ctypes.c_size_t)]


class _MouseEvent(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long), ("data", ctypes.c_ulong),
                ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_size_t)]


class InputWatch:
    enabled = True              # tests turn it off (conftest)

    def __init__(self, on_input, on_stop, counts, whose_window=None, talk_keys=None,
                 clock=time.monotonic, keys_only=False):
        """on_input(browser): the user used the PC (quick, called on the hook
        thread); browser: a click, the wheel or a key in Mist's own browser.
        on_stop(): Esc twice (called on its own thread). counts(moving):
        whether input matters now. whose_window(point or None): the window
        under the pointer (or, for None, with the keyboard) is "mist" (one of
        Mist's own), "browser" (Mist's browser) or "". talk_keys(): the Talk
        shortcut as (modifier flags, key). keys_only: no mouse hook (a
        watched window needs only Esc twice)."""
        self._keys_only = keys_only
        self._on_input, self._on_stop, self._counts = on_input, on_stop, counts
        self._whose_window = whose_window or self._window_owner
        self._browser_pids = {}                       # pid -> is it Mist's browser?
        self._talk_keys = talk_keys or (lambda: None)
        self._clock = clock
        self._mods = 0
        self._esc_down = False
        self._esc_at = None
        self._last_xy = None
        self._moved = 0.0
        self._moved_since = 0.0
        self._thread = None
        self._tid = 0
        self._u = None
        self._quit = False

    # Title: one key event
    def _key(self, vk, down, injected):
        if injected:
            return
        flag = _VK_MODS.get(vk)
        if flag:
            self._mods = (self._mods | flag) if down else (self._mods & ~flag)
            return                                    # a modifier alone does nothing
        if vk == VK_ESCAPE:
            if not down:
                self._esc_down = False
                return
            if self._esc_down:
                return                                # held down: auto-repeat
            self._esc_down = True
            now = self._clock()
            if self._esc_at is not None and now - self._esc_at <= ESC_GAP_S:
                self._esc_at = None
                threading.Thread(target=self._on_stop, daemon=True, name="EscStop").start()
                return
            self._esc_at = now
            return                                    # maybe the first of two: no pause
        if not down:
            return
        self._esc_at = None                           # Esc, another key, Esc is not a double
        if vk in _VK_PASSIVE or (self._mods, vk) == self._talk_keys():
            return
        if self._counts(False):
            self._report(self._whose_window(None))

    # Title: one mouse event
    def _mouse(self, message, x, y, injected):
        last, self._last_xy = self._last_xy, (x, y)
        if injected:
            return
        if message == WM_MOUSEMOVE:
            if last is None or not self._counts(True):
                self._moved = 0.0
                return
            now = self._clock()
            if now - self._moved_since > MOVE_WINDOW_S:
                self._moved, self._moved_since = 0.0, now
            self._moved += abs(x - last[0]) + abs(y - last[1])
            if self._moved < MOVE_PX:
                return
        elif message not in MOUSE_USE_MESSAGES or not self._counts(False):
            return
        whose = self._whose_window((x, y))
        if whose != "mist":
            self._moved = 0.0
        self._report(whose, moving=message == WM_MOUSEMOVE)

    # Title: pass on the user's input, unless it was on Mist's own window
    def _report(self, whose, moving=False):
        if whose != "mist":
            self._on_input(whose == "browser" and not moving)   # passing over it is not using it

    # Title: whose window is under the point (or has the keyboard)?
    def _window_owner(self, point):
        from ctypes import wintypes

        u = self._u
        hwnd = u.GetForegroundWindow() if point is None else u.WindowFromPoint(wintypes.POINT(*point))
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(u.GetAncestor(hwnd, GA_ROOT) or hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            return "mist"
        known = self._browser_pids.get(pid.value)     # one process lookup per program
        if known is None:
            try:
                exe = psutil.Process(pid.value).exe().lower()
            except Exception:
                exe = ""                              # unreadable (another user's): not Mist's
            known = self._browser_pids[pid.value] = any(h in exe for h in PLAYWRIGHT_PATH_HINTS)
        return "browser" if known else ""

    # Title: a private typed user32
    @staticmethod
    def _win32():
        from ctypes import wintypes

        u = ctypes.WinDLL("user32", use_last_error=True)
        proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, proc_t, wintypes.HINSTANCE, wintypes.DWORD]
        u.SetWindowsHookExW.restype = wintypes.HANDLE
        u.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        u.CallNextHookEx.restype = ctypes.c_ssize_t
        u.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        u.GetForegroundWindow.restype = wintypes.HWND
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.WindowFromPoint.restype = wintypes.HWND
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                  wintypes.UINT, wintypes.UINT]
        u.PeekMessageW.argtypes = u.GetMessageW.argtypes + [wintypes.UINT]
        u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                         wintypes.LPARAM]
        return u, proc_t

    def _run(self):
        from ctypes import wintypes

        hooks = []
        u = None
        try:
            u, proc_t = self._win32()
            self._u = u

            def on_key(code, wparam, lparam):
                try:
                    if code == 0:
                        e = _KeyEvent.from_address(lparam)
                        self._key(e.vk, wparam in (WM_KEYDOWN, WM_SYSKEYDOWN),
                                  bool(e.flags & LLKHF_INJECTED))
                except Exception:
                    pass                              # never hold up the user's input
                return u.CallNextHookEx(None, code, wparam, lparam)

            def on_mouse(code, wparam, lparam):
                try:
                    if code == 0:
                        e = _MouseEvent.from_address(lparam)
                        self._mouse(wparam, e.x, e.y, bool(e.flags & LLMHF_INJECTED))
                except Exception:
                    pass
                return u.CallNextHookEx(None, code, wparam, lparam)

            procs = [proc_t(on_key), proc_t(on_mouse)]        # must outlive the hooks
            k = ctypes.WinDLL("kernel32")
            k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            k.GetModuleHandleW.restype = wintypes.HMODULE
            module = k.GetModuleHandleW(None)
            msg = wintypes.MSG()
            u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # creates this thread's queue
            self._tid = k.GetCurrentThreadId()
            kinds = (WH_KEYBOARD_LL,) if self._keys_only else (WH_KEYBOARD_LL, WH_MOUSE_LL)
            for kind, proc in zip(kinds, procs):
                hook = u.SetWindowsHookExW(kind, proc, module, 0)
                if hook:
                    hooks.append(hook)
                else:
                    print(f"[Control] input watch: hook {kind} not installed "
                          f"(error {ctypes.get_last_error()})")
            while hooks and not self._quit and u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        except Exception as e:
            print(f"[Control] input watch unavailable ({type(e).__name__})")
        finally:
            for hook in hooks:
                u.UnhookWindowsHookEx(hook)
            self._tid = 0

    # Title: a task starts
    def start(self):
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="InputWatch")
        self._thread.start()

    # Title: the task ended: the hooks go away
    def stop(self):
        self._quit = True
        try:
            if self._tid:
                self._u.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        except Exception:
            pass


# ============================================================
# WATCHING A WINDOW
# ============================================================
# "Tell me when X is finished": Api WATCHING A WINDOW runs watch_window on its
# own JobRunner. No model call, no screenshot: the title every WATCH_POLL_S,
# and the window's accessibility text (core/screen.py WatchedText) less often
# when a read is slow. WatchRules keeps fingerprints and counts only, never a
# title or text, and says what was seen, never that something is finished:
#   closed      the window is gone (or hidden)
#   words       the words to wait for appeared (more of them than before)
#   quiet       it changed several times, then nothing for WATCH_QUIET_S
#   still       it changed once or twice or never, and nothing for WATCH_STILL_S
#   hint        quiet or still while waiting for words: told once, goes on
#   never-read  the window is a never-read app's or site's now: nothing is read
#   timeout     the time limit passed

WATCH_POLL_S = 2.0
WATCH_TEXT_EVERY_S = 4.0
WATCH_TEXT_SLOWEST_S = 30.0     # a slow window is still read this often
WATCH_READ_SHARE = 20           # reading takes at most about 1/20 of the time
WATCH_QUIET_S = 30.0
WATCH_STILL_S = 120.0
WATCH_ACTIVE_CHANGES = 3        # fewer: a clock or one repaint, not work going on
WATCH_GONE_POLLS = 2
WATCH_STEP_MAX_S = 10.0         # a PC that slept was not "quiet" meanwhile
NOT_READ = object()             # the text was not read on this look


# Title: the windows a watch may look at, front to back
def _watchable_windows():
    """[(hwnd, title, cloaked)] of the visible top-level windows that are not
    MistAI's. The title of a never-read window is None: it is not compared."""
    import win32gui
    import win32process

    out = []

    def visit(h, _):
        if not win32gui.IsWindowVisible(h):
            return True
        pid = _window_pid(win32gui, win32process, h)
        if pid in (None, os.getpid()) or win32gui.GetWindowLong(h, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
            return True
        title = None if never_read(h) else win32gui.GetWindowText(h)
        if title is None or title.strip():
            out.append((h, title, _is_cloaked(h)))
        return True

    win32gui.EnumWindows(visit, None)
    return out


# Title: is a window drawn nowhere (a suspended Store app, another desktop)?
def _is_cloaked(hwnd):
    value = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(int(hwnd)), 14,
                                                   ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        return False
    return bool(value.value)


# Title: which window does the user mean?
def find_window(name):
    """(hwnd, "") or (0, why): "none", "many" or "never-read". An exact title,
    else part of a title, else the app's windows: (hwnd, "app"), to be said,
    because an app is matched by one word too ("Claude Code" is no window of
    VS Code's until its title says so). An empty name is the window
    in front (never MistAI's own). Several different windows = "many", never
    a guess; several with the same title = the one used last."""
    want = " ".join(str(name or "").split()).casefold()
    if not want:
        hwnd = foreground_for_reading()[0]
        if not hwnd:
            return 0, "none"
        return (0, "never-read") if never_read(hwnd) else (hwnd, "")

    def of_app(h):
        try:
            return window_belongs_to(h, want)
        except Exception:
            return False

    rows = _watchable_windows()
    same = lambda t: " ".join(t.split()).casefold()
    readable = [(h, same(t), c) for h, t, c in rows if t is not None]
    found = [r for r in readable if r[1] == want] or [r for r in readable if want in r[1]]
    by_app = not found
    found = found or [r for r in readable if of_app(r[0])]
    found = [r for r in found if not r[2]] or found
    if not found:
        blocked = any(t is None and of_app(h) for h, t, _c in rows)
        return 0, "never-read" if blocked else "none"
    if len({r[1] for r in found}) > 1:
        return 0, "many"
    return found[0][0], "app" if by_app else ""


# Title: decides from titles and text what there is to tell the user
class WatchRules:
    def __init__(self, words="", limit_s=3600.0):
        words = " ".join(str(words or "").split()).casefold()
        self._rx = (re.compile(r"(?<!\w)" + re.escape(words) + r"(?!\w)") if words else None)
        self.limit_s = float(limit_s)
        self.elapsed = 0.0          # real seconds
        self.changes = 0
        self.text_seen = False      # its text could be read at least once
        self.words_at_start = False
        self.minimized = False
        self._now = 0.0             # seconds really watched (see WATCH_STEP_MAX_S)
        self._marks = {}            # "title"/"text" -> fingerprint
        self._changed_at = {}
        self._looked_at = {}
        self._counts = {}           # "title"/"text" -> fewest times the words were there
        self._gone = 0
        self._hinted = False

    # Title: one new title or text; True when the words appeared in it
    def _note(self, kind, value):
        value = " ".join(value.split()).casefold()
        mark, first = hash(value), kind not in self._marks
        if first or self._marks[kind] != mark:
            self.changes += 0 if first else 1
            self._marks[kind], self._changed_at[kind] = mark, self._now
        self._looked_at[kind] = self._now
        if self._rx is None:
            return False
        count = len(self._rx.findall(value))
        if first:
            self._counts[kind] = count
            self.words_at_start = self.words_at_start or count > 0
        appeared = count > self._counts[kind]
        self._counts[kind] = min(self._counts[kind], count)
        return appeared

    # Title: how long has everything it can see been the same?
    def quiet_s(self):
        """Up to the last look: a window that stopped answering is not quiet."""
        return min((self._looked_at[k] - self._changed_at[k] for k in self._marks), default=0.0)

    # Title: one look at the window
    def step(self, dt, title, text=NOT_READ, minimized=False):
        """The outcome (see above) or None. title None = the window is gone;
        text NOT_READ = not looked at now, None or "" = could not be read."""
        self.elapsed += dt
        self._now += min(dt, WATCH_STEP_MAX_S)
        if title is None:
            self._gone += 1
            if self._gone >= WATCH_GONE_POLLS:
                return "closed"
        else:
            self._gone, self.minimized = 0, bool(minimized)
            appeared = self._note("title", title)
            if text is not NOT_READ and text:
                self.text_seen = True
                appeared = self._note("text", text) or appeared
            if appeared:
                return "words"
            quiet, busy = self.quiet_s(), self.changes >= WATCH_ACTIVE_CHANGES
            # An unchanged title alone says nothing about a window whose text can't be read.
            if (self.text_seen or self.changes) and quiet >= (WATCH_QUIET_S if busy else WATCH_STILL_S):
                if self._rx is None:
                    return "quiet" if busy else "still"
                if not self._hinted:
                    self._hinted = True
                    return "hint"
        return "timeout" if self.elapsed >= self.limit_s else None


# Title: the window's title now, or None when it is gone
def _watched_title(hwnd, pid):
    """(title, minimized); (None, False) for a closed or hidden window, or
    when Windows gave its handle to another program."""
    import win32gui
    import win32process

    try:
        if (win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd)
                and win32process.GetWindowThreadProcessId(hwnd)[1] == pid):
            return win32gui.GetWindowText(hwnd), bool(win32gui.IsIconic(hwnd))
    except Exception:
        pass
    return None, False


# Title: look once: never-read is asked before and after reading
def watch_look(hwnd, pid, read=None):
    """(title, text, minimized, never_read). ``read``() gives the text, None =
    not now. Nothing read from a window that is never-read by now is kept."""
    title, minimized = _watched_title(hwnd, pid)
    if title is None:
        return None, NOT_READ, False, False
    blocked = never_read(hwnd)
    text = NOT_READ if blocked or read is None else read()
    if blocked or never_read(hwnd):
        # A window that closed meanwhile can't be looked up: closed, not never-read.
        gone = _watched_title(hwnd, pid)[0] is None
        return None, NOT_READ, False, not gone
    return title, text, minimized, False


# Title: watch until there is something to tell (runs as a background job)
def watch_window(job, hwnd, pid, rules, read, on_hint=lambda: None, clock=time.monotonic):
    """The outcome. ``read``() returns the window's text or None. The first
    look (the start of the watch) was already given to ``rules``."""
    last, next_text = clock(), 0.0
    while True:
        job.sleep(WATCH_POLL_S)
        now = clock()
        due = now >= next_text
        title, text, minimized, blocked = watch_look(hwnd, pid, read if due else None)
        job.check()
        if blocked:
            return "never-read"
        if due:
            cost = clock() - now
            next_text = clock() + max(WATCH_TEXT_EVERY_S,
                                      min(WATCH_TEXT_SLOWEST_S, cost * WATCH_READ_SHARE))
        outcome = rules.step(now - last, title, text, minimized)
        last = now
        if outcome == "hint":
            on_hint()
        elif outcome:
            return outcome
