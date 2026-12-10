# ============================================================
# CORE PACKAGE
# ============================================================
"""MistAI core: agent, planner, executor, tools, screen, voice, orb, memory."""

# ============================================================
# COMTYPES CACHE BEFORE ANY CORE MODULE
# ============================================================
# core.click_handler and core.enhanced_utils import pywinauto at import time,
# which makes comtypes generate its UIAutomation wrapper. Under an all-users
# Python (C:\Python313) whose cached wrapper is stale, comtypes would rewrite
# it in site-packages and fail with PermissionError, so `from core.api import
# Api` crashed before main() ran. The package runs first for every
# `core.*` import (the app, tests, tools scripts), so the user-writable cache
# is set here (config.COMTYPES CACHE; stdlib-only import). Windows only;
# safe to repeat; never raises; quiet (main() logs the mode into the run log).
import sys as _sys

if _sys.platform == "win32":
    try:
        from .config import configure_comtypes_cache as _configure_comtypes_cache

        _configure_comtypes_cache(quiet=True)
    except Exception:
        pass
