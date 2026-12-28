"""
run_log.py -- each run's console output, saved to a file.

SECTION INDEX
  1. SETTINGS AND NAMES
  2. THE TEE (what the console shows, also into the file)
  3. ROTATION (only MistAI's own run_*.log files)
  4. INSTALL / ENABLE / SHUTDOWN

What the console shows (stdout and stderr: prints, tracebacks, uncaught
exceptions in any thread) is copied as-is to
~/MistAI/logs/run_<YYYYMMDD_HHMMSS>.log and to last_run.log (a plain
second copy, rewritten each run: no symlinks on Windows). Nothing is added
but a header line (time, version, Python, frozen, a few setting flags:
names and short values only, never a key or path) and an end line. The
console is already content-free unless MISTAI_VERBOSE_LOGS=1 (config
verbose_logs), and the file holds exactly the same text. stderr lines the
console filter hides (assistant.py FilteredStderr.shows) are not saved.

Writes are buffered in memory and flushed by a daemon thread every
FLUSH_S, at exit (atexit), after an uncaught exception, and when the
buffer passes FLUSH_BYTES. A native crash (no Python left to run) loses at
most the last FLUSH_S of text; its stack is in crash.log. A run's file stops
at FILE_MAX_BYTES (one line says so). Any write failure turns the file off
for the rest of the run and prints one console line; the console itself is
never affected.

On: Settings > Run logs "Save run logs" (user_profile run_log, default
on; read straight from the database at start, before Api exists) unless
MISTAI_RUN_LOG=0 (or 1) overrides it.
"""

import atexit
import os
import re
import sys
import threading
import time

# ============================================================
# SETTINGS AND NAMES
# ============================================================

RUN_LOG_KEEP = 10                     # run_*.log files kept, this run's included
RUN_LOG_TOTAL_BYTES = 20 * 1024 * 1024
FILE_MAX_BYTES = 5 * 1024 * 1024      # one run's file stops here
FLUSH_S = 2.0
FLUSH_BYTES = 64 * 1024
LAST_RUN_NAME = "last_run.log"
RUN_NAME_RX = re.compile(r"^run_\d{8}_\d{6}(?:_\d{1,3})?\.log$")
PROFILE_KEY = "run_log"
ENV_FLAG = "MISTAI_RUN_LOG"

# Settings named on the header line. Values are shown only when they are a
# short plain token (else just "set"); secrets (MISTAI_API_KEY,
# COHERE_API_KEY) and paths are never in this list.
HEADER_FLAGS = (
    "MISTAI_USE_BACKEND", "MISTAI_VERBOSE_LOGS", "MISTAI_LAZY_VISION", "MISTAI_VISION_GATING",
    "MISTAI_UIA_FIRST", "MISTAI_BATCH_STEPS", "MISTAI_WINDOW_EVENTS", "MISTAI_NARRATION",
    "MISTAI_SEARCH_ENGINE", "MISTAI_CONFIRM_LISTEN", "MISTAI_CONFIRM_REMINIMIZE",
    "MISTAI_SKIP_VERIFIED_READ", "MISTAI_TASK_ACK", "MISTAI_SINGLE_SHOT",
    "MISTAI_ROUTER_VIA_AGENT", "MISTAI_CHAT_TIMEOUT", "MISTAI_HISTORY_HOURS",
    "MISTAI_BROWSER_SEED_PROFILE", "MISTAI_ORB_FLIGHT", "MISTAI_ORB_POINTER",
    "MISTAI_ORB_IDLE_DRIFT", "MISTAI_ORB_PANELS", "MISTAI_UNATTENDED", "MISTAI_VOICE_DIAG",
    "MISTAI_SCRUB_OUTBOUND", "MISTAI_RUN_LOG", "MISTAI_INPUT_PAUSE",
)
_TOKEN_RX = re.compile(r"^[A-Za-z0-9_.,+-]{1,24}$")


def logs_dir():
    return os.path.join(os.path.expanduser("~"), "MistAI", "logs")


def env_override():
    """True/False when MISTAI_RUN_LOG is set to 1/0 (on/off, true/false),
    else None."""
    v = str(os.environ.get(ENV_FLAG, "")).strip().lower()
    if v in ("1", "on", "true", "yes"):
        return True
    if v in ("0", "off", "false", "no"):
        return False
    return None


def profile_setting(db_path=None):
    """The saved "Save run logs" switch (True/False), None when nothing is
    saved or the database can't be read. Read-only; never creates the file."""
    import sqlite3

    if db_path is None:
        from .config import memory_db_path

        db_path = memory_db_path()
    if not db_path or not os.path.isfile(db_path):
        return None
    try:
        uri = "file:" + os.path.abspath(db_path).replace("\\", "/") + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        try:
            row = conn.execute("SELECT value FROM user_profile WHERE key=?",
                               (PROFILE_KEY,)).fetchone()
        finally:
            conn.close()
    except Exception:
        return None
    if not row:
        return None
    return str(row[0]).strip().lower() != "off"


def enabled_at_start(db_path=None):
    """The env override, else the saved switch, else on."""
    env = env_override()
    if env is not None:
        return env
    saved = profile_setting(db_path)
    return True if saved is None else saved


def header_line(version="", now=None):
    """The first line of a run's file: no content, no secrets."""
    try:
        from .config import verbose_logs

        verbose = "on" if verbose_logs() else "off"
    except Exception:
        verbose = "?"
    flags = []
    for name in HEADER_FLAGS:
        v = os.environ.get(name)
        if v is None:
            continue
        v = v.strip()
        flags.append(f"{name}={v}" if _TOKEN_RX.match(v) else f"{name}=set")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
    py = ".".join(str(p) for p in sys.version_info[:3])
    return (f"=== MistAI run started {stamp} | v{version or '?'} | Python {py} | "
            f"frozen {'yes' if getattr(sys, 'frozen', False) else 'no'} | pid {os.getpid()} | "
            f"verbose logs {verbose} | flags: {', '.join(flags) or 'none set'} ===")


# ============================================================
# THE TEE (what the console shows, also into the file)
# ============================================================

class RunLog:
    """The open run file (+ last_run.log copy) and its buffer. All writes go
    through write(); flush() writes the buffer to both files. Never raises."""

    def __init__(self, folder, version="", clock=time.time, echo=None):
        self.folder = folder
        self.version = version
        self.clock = clock
        self.echo = echo or (lambda line: _console_line(line))
        self.path = ""
        self._files = []
        self._buf = []
        self._buf_bytes = 0
        self._written = 0
        self._lock = threading.RLock()
        self.active = False
        self.capped = False
        self.ended = False

    # -- open / close ---------------------------------------------------------
    def open(self):
        """Create this run's file and last_run.log; prune old run files.
        False (and one console line) when the folder isn't writable."""
        try:
            os.makedirs(self.folder, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(self.clock()))
            path, n = os.path.join(self.folder, f"run_{stamp}.log"), 1
            while os.path.exists(path) and n < 100:
                path = os.path.join(self.folder, f"run_{stamp}_{n}.log")
                n += 1
            f = open(path, "x", encoding="utf-8", errors="replace", newline="")
            files = [f]
            try:
                files.append(open(os.path.join(self.folder, LAST_RUN_NAME), "w",
                                  encoding="utf-8", errors="replace", newline=""))
            except Exception:
                pass                       # the run file alone still works
            self._files, self.path = files, path
        except Exception as e:
            self.echo(f"[RunLog] run log not saved ({type(e).__name__})")
            return False
        prune(self.folder, keep_path=self.path)
        self.active = True
        self._emit(header_line(self.version, self.clock()) + "\n")
        self.flush()
        return True

    def end(self, how="normal exit"):
        """The end line, flush, close. Idempotent."""
        with self._lock:
            if self.ended or not self.active:
                self.ended = True
                return
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock()))
            self._emit(f"=== MistAI run ended {stamp} ({how}) ===\n", force=True)
            self.flush()
            self.ended = True
            self.close()

    def close(self):
        with self._lock:
            self.active = False
            for f in self._files:
                try:
                    f.close()
                except Exception:
                    pass
            self._files = []

    # -- writing --------------------------------------------------------------
    def write(self, text):
        if not self.active or not text:
            return
        with self._lock:
            self._emit(text)
            if self._buf_bytes >= FLUSH_BYTES:
                self.flush()

    def _emit(self, text, force=False):
        if self.capped and not force:
            return
        size = len(text.encode("utf-8", "replace"))
        if not force and self._written + self._buf_bytes + size > FILE_MAX_BYTES:
            self.capped = True
            text = ("\n[RunLog] size cap reached "
                    f"({FILE_MAX_BYTES // (1024 * 1024)} MB); the rest of this run is not saved\n")
            size = len(text)
        self._buf.append(text)
        self._buf_bytes += size

    def flush(self):
        with self._lock:
            if not self._buf or not self._files:
                return
            data, self._buf = "".join(self._buf), []
            self._written += self._buf_bytes
            self._buf_bytes = 0
            try:
                for f in self._files:
                    f.write(data)
                    f.flush()
            except Exception as e:
                self.close()
                self.echo(f"[RunLog] writing stopped ({type(e).__name__})")


def _console_line(line):
    """One line on the real console, bypassing the tee (never into the file)."""
    try:
        out = sys.__stdout__
        if out is not None:
            out.write(line + "\n")
            out.flush()
    except Exception:
        pass


# One lock for every Tee (stdout and stderr): a whole line goes to the console
# and the run log before another thread's line can start. print() writes its
# text and its newline separately, so without this two threads interleaved
# ("[Browser] Firefox started[Browser] waited ..."). Each thread collects its
# own partial line; a line is passed on once complete (or past LINE_BUF_MAX,
# or on flush()).
_LINE_LOCK = threading.RLock()
LINE_BUF_MAX = 8192


class Tee:
    """A stream wrapper: whole lines go to the wrapped stream exactly as
    before and, when they are shown, to the run log, one line at a time under
    _LINE_LOCK (line-atomic across threads). A wrapped stream with a
    shows(text) method (assistant.py FilteredStderr) decides what counts as
    shown, per line. inner None (a windowed frozen app): file only."""

    def __init__(self, inner, log):
        self._inner = inner
        self._log = log
        self._local = threading.local()

    def write(self, text):
        if not isinstance(text, str):
            text = str(text)
        if not text:
            return 0
        buf = getattr(self._local, "buf", "") + text
        cut = buf.rfind("\n") + 1
        if cut == 0 and len(buf) < LINE_BUF_MAX:
            self._local.buf = buf
            return len(text)
        if cut == 0:
            cut = len(buf)
        self._local.buf = buf[cut:]
        self._emit(buf[:cut])
        return len(text)

    def _emit(self, chunk):
        inner = self._inner
        shows = getattr(inner, "shows", None)
        with _LINE_LOCK:
            for line in chunk.splitlines(keepends=True):
                if inner is not None:
                    try:
                        inner.write(line)
                    except Exception:
                        pass
                try:
                    if not callable(shows) or shows(line):
                        self._log.write(line)
                except Exception:
                    pass

    def flush(self):
        rest = getattr(self._local, "buf", "")
        if rest:
            self._local.buf = ""
            self._emit(rest)
        if self._inner is not None:
            try:
                self._inner.flush()
            except Exception:
                pass

    def __getattr__(self, name):          # encoding, isatty, fileno, ... of the console
        inner = self.__dict__.get("_inner")
        if inner is None:
            raise AttributeError(name)
        return getattr(inner, name)


# ============================================================
# ROTATION (only MistAI's own run_*.log files)
# ============================================================

def prune(folder, keep_path="", keep=RUN_LOG_KEEP, total=RUN_LOG_TOTAL_BYTES):
    """Delete the oldest run_*.log files in folder (and only those: exact
    names, regular files, not links) until at most `keep` remain and the
    old ones plus this run's room (FILE_MAX_BYTES) fit in `total`. keep_path
    (this run) is never deleted. Returns how many were deleted; never raises."""
    try:
        names = [n for n in os.listdir(folder) if RUN_NAME_RX.match(n)]
    except Exception:
        return 0
    entries = []
    for n in names:
        p = os.path.join(folder, n)
        if keep_path and os.path.normcase(os.path.abspath(p)) == os.path.normcase(
                os.path.abspath(keep_path)):
            continue
        try:
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            st = os.stat(p)
        except Exception:
            continue
        entries.append((n, p, st.st_size))   # the name carries the start time
    entries.sort()
    slots = keep - (1 if keep_path else 0)
    used = sum(size for _, _, size in entries) + (FILE_MAX_BYTES if keep_path else 0)
    deleted = 0
    while entries and (len(entries) > slots or used > total):
        _n, p, size = entries.pop(0)
        try:
            os.remove(p)
            deleted += 1
            used -= size
        except Exception:
            used -= size                     # in use or protected: skip it, never retry
    return deleted


# ============================================================
# INSTALL / ENABLE / SHUTDOWN
# ============================================================

_state = {"log": None, "out": None, "err": None, "flusher": None, "hooked": False,
          "version": "", "folder": None}
_state_lock = threading.Lock()


def current():
    """The active RunLog, or None."""
    log = _state["log"]
    return log if log is not None and log.active else None


def install(version="", folder=None, enabled=None):
    """Start saving the console to a run file (main(), first thing). Wraps
    sys.stdout/sys.stderr once; enabled None = enabled_at_start(). Returns
    the file path, or "" when off or not writable. Never raises."""
    try:
        _state["version"] = version or _state["version"]
        _state["folder"] = folder or _state["folder"]
        if enabled is None:
            enabled = enabled_at_start()
        if not enabled:
            _wrap_streams()             # line-atomic console even with the file off
            return ""
        return _start()
    except Exception as e:
        _console_line(f"[RunLog] run log not saved ({type(e).__name__})")
        return ""


def _wrap_streams():
    """Wrap sys.stdout/sys.stderr in a Tee once (they write to the current
    RunLog, if any, through _Proxy)."""
    if not isinstance(sys.stdout, Tee):
        _state["out"] = sys.stdout
        sys.stdout = Tee(sys.stdout, _Proxy())
    if not isinstance(sys.stderr, Tee):
        _state["err"] = sys.stderr
        sys.stderr = Tee(sys.stderr, _Proxy())


def _start():
    with _state_lock:
        if current() is not None:
            return current().path
        log = RunLog(_state["folder"] or logs_dir(), _state["version"])
        if not log.open():
            return ""
        _state["log"] = log
        _wrap_streams()
        if not _state["hooked"]:
            _hook()
            _state["hooked"] = True
        if _state["flusher"] is None or not _state["flusher"].is_alive():
            t = threading.Thread(target=_flush_loop, daemon=True, name="RunLogFlush")
            _state["flusher"] = t
            t.start()
        return log.path


class _Proxy:
    """What the Tees write to: the current RunLog, if any (so turning the
    switch off and on never re-wraps the streams)."""

    def write(self, text):
        log = current()
        if log is not None:
            log.write(text)


def _flush_loop():
    while True:
        time.sleep(FLUSH_S)
        log = current()
        if log is not None:
            log.flush()


def _hook():
    """Flush after an uncaught exception (main thread or any other) once
    Python has printed it; end the file at exit."""
    prev = sys.excepthook

    def excepthook(t, v, tb):
        try:
            prev(t, v, tb)
        finally:
            log = current()
            if log is not None:
                log.end("uncaught exception")

    sys.excepthook = excepthook
    prev_thread = threading.excepthook

    def thread_hook(args):
        try:
            prev_thread(args)
        finally:
            log = current()
            if log is not None:
                log.flush()

    threading.excepthook = thread_hook
    atexit.register(shutdown)


def shutdown(how="normal exit"):
    """The end line and the last flush (atexit). Never raises."""
    try:
        log = current()
        if log is not None:
            log.end(how)
    except Exception:
        pass


def set_enabled(on):
    """The Settings switch at run time: on starts a new run file from now,
    off ends the current one (its end line says so). Never raises."""
    try:
        if on:
            return bool(_start())
        log = current()
        if log is not None:
            log.end("run log turned off in Settings")
        return True
    except Exception:
        return False
