"""
main.py — MistAI entry point.

Run with:  python main.py
"""

import logging
import os
import sys
import warnings
import atexit

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.CRITICAL)
for logger_name in logging.root.manager.loggerDict:
    logging.getLogger(logger_name).setLevel(logging.CRITICAL)

os.environ["PYWEBVIEW_LOG"] = "none"


class FilteredStderr:
    """Suppresses noisy pywebview/CEF chatter on stderr without hiding real errors."""

    _BLOCKED = [
        "pywebview", "CoreWebView2", "__abstractmethods__",
        "AllowExternalDrop", "CanGoBack", "CanGoForward", "ZoomFactor",
    ]

    def shows(self, message):
        """Whether the console shows this text (the run log saves only that)."""
        return not any(b in message for b in self._BLOCKED)

    def write(self, message):
        if self.shows(message) and sys.__stderr__ is not None:
            sys.__stderr__.write(message)

    def flush(self):
        pass


sys.stderr = FilteredStderr()

# comtypes' generated modules go to a user-writable cache BEFORE anything
# imports pywinauto (core.click_handler does at import time); else a stale
# all-users cache crashes the next import with PermissionError. core/__init__
# does this too; this line keeps the order explicit. No-op off Windows.
from core.config import configure_comtypes_cache  # noqa: E402
configure_comtypes_cache(quiet=True)

import webview  # noqa: E402  (must come after stderr filtering / env setup)

from core import app_window, run_log  # noqa: E402
from core.api import Api  # noqa: E402
from core.caption import show_splash, start_tk_root  # noqa: E402
from ui.html import HTML  # noqa: E402
from core.config import (  # noqa: E402
    VERSION, configure_comtypes_cache, enable_crash_log, get_resource_path, setup_tesseract,
)

try:
    import core.phone_link as phone_link  # noqa: E402  (private: not in git or the EXE)
except ModuleNotFoundError:
    phone_link = None


def main():
    # A native crash leaves every thread's stack in ~/MistAI/crash.log, next to
    # memory.db (frames only, no content, capped at ~200 KB); works frozen.
    enable_crash_log()
    # The console, also saved to ~/MistAI/logs/run_<time>.log + last_run.log
    # (core/run_log.py; Settings "Save run logs", MISTAI_RUN_LOG=0 = off).
    run_log.install(VERSION)
    # comtypes' generated COM modules (the Windows voice, UI Automation) go to
    # a user-writable cache, never site-packages or the frozen unpack folder.
    configure_comtypes_cache()
    print(f"[MistAI v{VERSION}] Starting...")
    app_window.set_taskbar_identity()     # before the first window
    start_tk_root()
    show_splash(get_resource_path)
    setup_tesseract()

    api = Api()
    # open_app's Start-apps list (Get-StartApps, ~3 s): read in the
    # background so startup does not wait and lookups take milliseconds.
    api.start_apps.preload()
    # Settings > Speech "Speech engine": the on-PC model loads in the
    # background, once (nothing to do when Google is chosen).
    api.start_speech_engine()
    # Settings "Start Mist's browser early" (default off): MistAI's Firefox
    # starts in the background once the app has been idle a little while.
    api.prestart_browser_when_idle()
    window = webview.create_window(
        f"MistAI v{VERSION}",
        html=HTML,
        js_api=api,
        width=900,
        height=700,
        resizable=True,
    )
    api._window = window
    app_window.use_app_icon(window)
    # Closing the window quits MistAI: the orb and its panels close with it.
    app_window.quit_on_close(window, api, webview.windows)
    api.start_floating_orb_if_enabled()   # Settings > Floating orb (off by default)
    # Settings > Voice & Listening "Start listening when MistAI starts" (off
    # by default): runtime listening starts on now; otherwise it starts off.
    api.start_listening_at_launch()
    # Settings > Speech "Hey Mist" (Beta, off by default).
    api.start_hey_mist_if_enabled()
    # The Talk shortcut (default Alt+M; Settings can change or turn it off):
    # Windows RegisterHotKey on its own thread; a failure leaves Talk working.
    api.start_talk_shortcut()
    # Welcome home's work notes (only while it is on): VS Code's project and
    # its git state, read while VS Code is in front; no screenshots.
    api.start_work_notes()
    # Background jobs (one at a time): jobs a closed run left running become
    # "interrupted" and ride along once with the missed-reminder notice.
    api.start_job_runner()
    # Settings > Assistant "Briefing at first launch" (off by default): the
    # day's first launch shows a short local summary 3 s after the page loads.
    api.start_briefing_when_ready(window)
    # Reminders with a due time (remind_me): a daemon checker fires them and,
    # once the page loads, shows the ones missed while Mist was closed.
    api.start_reminder_checker(window)
    # Optional private module: most copies of MistAI do not have it.
    phone = phone_link.start(api) if phone_link is not None else None
    def _cleanup():
        # Signal all background loops to stop before interpreter teardown.
        # The background job first: cancel it, then close its headless browser
        # and temp profile.
        try:
            api.stop_job_runner()
        except Exception:
            pass
        try:
            if phone is not None:
                phone.stop()             # frees the place for the other laptop
        except Exception:
            pass
        try:
            api.shutdown_wake_word_detection()
        except Exception:
            pass
        try:
            api.save_work_notes_at_exit()
        except Exception:
            pass
        try:
            api.stop_talk_shortcut()
        except Exception:
            pass
        try:
            api.stop_reminder_checker()
        except Exception:
            pass
        try:
            api.browser.close()          # Mist's own Firefox, never the user's
        except Exception:
            pass
    atexit.register(_cleanup)
    webview.start(debug=False, gui="edgechromium", private_mode=False)
    app_window.wait_for_task(api)
    _cleanup()
    app_window.end_process()

if __name__ == "__main__":
    main()
