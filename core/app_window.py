# ============================================================
# APP WINDOW
# ============================================================
#
# The main window's icon and what closing it does.
#
# SECTION INDEX
#   1. ICON
#   2. CLOSING QUITS
# ============================================================

"""The main window's icon, and quitting when it is closed."""

import os
import sys
import threading

# ============================================================
# ICON
# ============================================================
# pywebview takes the window icon from the running program, which is Python's
# own when started with `python assistant.py`. The same .ico the build puts in
# MistAI.exe is set on the window, so both look alike. MistAI has no tray icon.

ICON_FILE = os.path.join("mistaifaviocn", "favicon.ico")
APP_ID = "MistAI.Desktop"


def icon_path():
    """The bundled icon (the exe's unpack folder, else the repo)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, ICON_FILE)


def set_taskbar_identity():
    """Started from source, Windows groups the window under python.exe and
    shows Python's icon; an app id of its own gives it the window's icon. The
    exe has its own identity already (an id would split it from its pin)."""
    if getattr(sys, "frozen", False):
        return False
    try:
        import ctypes

        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID) == 0
    except Exception:
        return False


def use_app_icon(window):
    """Set the icon as the window is made, before it is shown. A failure
    leaves pywebview's own choice."""
    def apply():
        try:
            from System.Drawing import Icon  # pyright: ignore[reportMissingImports]  (pythonnet)

            window.native.Icon = Icon(icon_path())
        except Exception as e:
            print(f"[Window] icon not set ({type(e).__name__})")

    window.events.before_show += apply


# ============================================================
# CLOSING QUITS
# ============================================================
# pywebview returns from start() only when its LAST window is gone, and the
# floating orb and its panels are windows too (also while hidden). So closing
# the main window closes them; there is no background mode. A page call still
# running (a task) sits on a non-daemon thread that would keep the process, so
# main() ends it with end_process, and a deadline covers anything that hangs.

QUIT_DEADLINE_S = 20.0      # above the browser's own 10 s close
TASK_END_S = 3.0


def end_process(code=0):
    """The run log's end line, then out: no thread can hold the process."""
    from . import run_log

    run_log.shutdown()
    os._exit(code)


def wait_for_task(api, timeout=TASK_END_S):
    """Give a stopped task a moment to end its own running command, so no
    child process outlives MistAI. False: it did not end in time."""
    lock = getattr(api, "_agent_lock", None)
    if lock is None:
        return True
    if not lock.acquire(timeout=timeout):
        return False
    lock.release()
    return True


def _quit_deadline(seconds=QUIT_DEADLINE_S):
    def late():
        print("[Window] still closing -- ending now")
        end_process()

    t = threading.Timer(seconds, late)
    t.daemon = True
    t.start()
    return t


def quit_on_close(window, api, windows, deadline=_quit_deadline):
    """Closing ``window`` stops the task and closes every other window.
    ``windows``: pywebview's live list."""
    def closed():
        print("[Window] closed -- quitting")
        deadline()
        orb = getattr(api, "_orb", None)
        for step in (getattr(orb, "close", None), api.stop_current_task):
            try:
                if step is not None:
                    step()
            except Exception as e:
                print(f"[Window] quit step failed ({type(e).__name__})")
        for other in list(windows):
            try:
                if other is not window:
                    other.destroy()
            except Exception as e:
                print(f"[Window] a window did not close ({type(e).__name__})")

    window.events.closed += closed
