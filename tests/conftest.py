"""Keep test imports stable for both ``pytest`` and ``python -m pytest``."""

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ============================================================
# COMTYPES CACHE BEFORE PYWINAUTO
# ============================================================
# Test modules import pywinauto at collection, which makes comtypes generate
# its UIAutomation wrapper. With an all-users Python (C:\Python313) whose
# cached wrapper is stale, comtypes tries to rewrite it there and collection
# fails with PermissionError. core/__init__.py makes the same call when the
# package loads; this keeps it explicit before any test module is imported.
# No-op off Windows; never raises.
if sys.platform == "win32":
    from core import config as _config

    _config.configure_comtypes_cache(quiet=True)


import pytest


@pytest.fixture(autouse=True)
def _first_read_uses_vision(monkeypatch):
    """MISTAI_LAZY_VISION's default is 2 (a phase's first read is title + Open
    apps). The agent-loop tests were written for a vision first read; they keep
    it unless they set the variable. Tests that delenv it see the real default."""
    monkeypatch.setenv("MISTAI_LAZY_VISION", "0")


# ============================================================
# DESTRUCTIVE GUARD AND AUDIT ISOLATION
# ============================================================
# The guard (core/guard.py) reads the real foreground window and focus
# before input actions, and the executor appends to the audit trail. Tests
# never touch the desktop or ~/MistAI: the probe returns "nothing known",
# the Api's switch-before-probe is a no-op, and the audit file is per test.
# Guard tests pass their own contexts to guard.classify or patch these.

@pytest.fixture(autouse=True)
def _guard_and_audit_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("MISTAI_AUDIT_PATH", str(tmp_path / "audit.jsonl"))
    monkeypatch.delenv("MISTAI_UNATTENDED", raising=False)
    try:
        import core.guard as guard

        monkeypatch.setattr(guard, "read_ui_context", lambda *a, **k: guard.UIContext())
    except Exception:
        pass
    # type_text's read-back (click_handler TYPE CHECK) reads the real focused
    # control: None = no reader, so no TYPE CHECK sentence. Type-check tests
    # patch it with their own reads.
    try:
        import core.click_handler as ch

        monkeypatch.setattr(ch, "read_focused_text", lambda *a, **k: None)
    except Exception:
        pass
    api_mod = sys.modules.get("core.api")
    if api_mod is not None and hasattr(api_mod.Api, "_guard_prepare"):
        monkeypatch.setattr(api_mod.Api, "_guard_prepare", lambda self, action: None)
    # The launch title check raises a real window (switch_to_app) and the
    # Welcome home clap window starts a real timer: neither runs in tests
    # unless a test patches them back in. "" = no check (the screen is read).
    # The real methods stay reachable as API_ORIGINALS[name].
    # Folder names are never looked up on the real disk or in VS Code's record.
    stubs = {"launch_window_check": lambda self, app: ("", ""),
             "_named_folder_places": lambda self: ({}, [], []),
             "_welcome_after": lambda self, delay, fn: None}
    for name, stub in stubs.items():
        if api_mod is not None and hasattr(api_mod.Api, name):
            API_ORIGINALS.setdefault(name, getattr(api_mod.Api, name))
            monkeypatch.setattr(api_mod.Api, name, stub)


API_ORIGINALS = {}


# ============================================================
# SPEECH ENGINE ISOLATION
# ============================================================
# The voice tests fake recognize_google on their recognizers, so they run with
# Google selected; the on-PC engine's tests select it themselves (and never
# share a loaded or failed engine).

# Title: each test starts on the Google engine with a fresh on-PC engine
@pytest.fixture(autouse=True)
def _speech_engine_isolated(monkeypatch):
    from core import stt

    monkeypatch.setattr(stt, "_selected", stt.GOOGLE)
    monkeypatch.setattr(stt, "ENGINE", stt.LocalSpeech())
    monkeypatch.setattr(stt, "VOICE", stt.VoiceFinder())     # not loaded: loudness decides


# ============================================================
# NO SOUNDS
# ============================================================
# The wake and clap chimes (core/hey_mist.py) are never played in tests.

@pytest.fixture(autouse=True)
def _no_sounds(monkeypatch):
    from core import hey_mist

    monkeypatch.setattr(hey_mist, "play_sound", lambda name: None)
    monkeypatch.setattr(hey_mist, "stop_sound", lambda: None)


# ============================================================
# NO INPUT HOOKS
# ============================================================
# A running task watches the real mouse and keyboard (live_state.InputWatch).
# Tests install no hooks; its own tests feed events to _key and _mouse.

@pytest.fixture(autouse=True)
def _no_input_hooks(monkeypatch):
    from core import live_state

    monkeypatch.setattr(live_state.InputWatch, "enabled", False)


# ============================================================
# NO REAL CLIPBOARD AT THE GATE
# ============================================================
# A paste step reads the clipboard for secrets (core/authority.py). Tests see
# an empty one; the paste tests put their own text there.

@pytest.fixture(autouse=True)
def _gate_clipboard_empty(monkeypatch):
    from types import SimpleNamespace

    from core import authority

    monkeypatch.setattr(authority, "live_state", SimpleNamespace(read_text=lambda: ""))


# ============================================================
# NO SPARE POWERSHELL
# ============================================================
# A task keeps one PowerShell ready (core.api spare_shell). Tests start none;
# its own tests make their own SpareShell.

@pytest.fixture(autouse=True)
def _no_spare_shell(monkeypatch):
    api_mod = sys.modules.get("core.api")
    if api_mod is not None:
        monkeypatch.setattr(api_mod.spare_shell, "enabled", False)


# ============================================================
# PROVIDER HEALTH ISOLATION
# ============================================================
# config.PROVIDERS remembers, for the session, which model routes rejected
# the key. Each test starts with none benched.

@pytest.fixture(autouse=True)
def _provider_health_reset():
    try:
        from core import config

        config.PROVIDERS.reset()
    except Exception:
        pass
    yield
