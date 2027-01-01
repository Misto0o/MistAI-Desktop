# ============================================================
# VOICE TESTS
# ============================================================
#
# Wake word, push-to-talk, voice turns, voice timing and diagnostics.
#
# SECTION INDEX
#   1. LISTENING LOOP
#   2. WAKE WORD HELPERS (3)
#   3. WAKE WORD TESTS (3)
#   4. WAKE WORD MIC
#   5. WAKE WORD MAKE API
#   6. WAKE WORD TESTS (4)
#   7. WAKE WORD HELPERS (4)
#   8. WAKE WORD TESTS (5)
#   9. VOICE TIMING
#   10. VOICE TIMING HELPERS
#   11. VOICE TIMING TESTS
#   12. VOICE TIMING MIC
#   13. VOICE TIMING LISTEN API
#   14. VOICE TIMING TESTS (2)
#   15. VOICE TIMING WAKE API
#   16. VOICE TIMING TESTS (3)
#   17. VOICE TIMING LOOP MARKS
#   18. VOICE TIMING HELPERS (2)
#   19. VOICE TIMING TESTS (4)
#   20. PUSH TO TALK
#   21. PUSH TO TALK INLINE THREAD
#   22. PUSH TO TALK PTT API
#   23. PUSH TO TALK HELPERS
#   24. PUSH TO TALK TESTS
#   25. PUSH TO TALK HELPERS (2)
#   26. PUSH TO TALK TESTS (2)
#   27. PUSH TO TALK RECORDING LOCK
#   28. PUSH TO TALK TESTS (3)
#   29. SECOND PRESS
#   30. SECOND PRESS HELPERS
#   31. SECOND PRESS STREAM
#   32. SECOND PRESS MIC
#   33. SECOND PRESS REC
#   34. SECOND PRESS API
#   35. SECOND PRESS HELPERS (2)
#   36. SECOND PRESS TESTS
#   37. LISTEN SETTINGS
#   38. LISTEN SETTINGS HELPERS
#   39. LISTEN SETTINGS CLOCK
#   40. LISTEN SETTINGS MIC
#   41. LISTEN SETTINGS REC
#   42. LISTEN SETTINGS HELPERS (2)
#   43. LISTEN SETTINGS TESTS
#   44. VOICE DIAGNOSTICS
#   45. VOICE DIAGNOSTICS HELPERS
#   46. VOICE DIAGNOSTICS MIC
#   47. VOICE DIAGNOSTICS HELPERS (2)
#   48. VOICE DIAGNOSTICS API
#   49. VOICE DIAGNOSTICS HELPERS (3)
#   50. VOICE DIAGNOSTICS TESTS
#   51. VOICE TURNS
#   52. VOICE TURNS HELPERS
#   53. VOICE TURNS VOICE API
#   54. VOICE TURNS HELPERS (2)
#   55. VOICE TURNS TESTS
#   56. VOICE TURNS HELPERS (3)
#   57. VOICE TURNS TESTS (3)
#   58. VOICE TURNS HELPERS (4)
#   59. API ERROR RESULT
#   60. VOICE TURNS TESTS (4)
#   61. VOICE TURNS HELPERS (5)
#   62. VOICE TURNS TESTS (5)
#   63. VOICE TURNS HELPERS (6)
#   64. VOICE TURNS FAKE TIMER
#   65. VOICE TURNS HELPERS (7)
#   66. VOICE TURNS TESTS (6)
#   67. AUDIO LEVELS
#   68. AUDIO LEVELS HELPERS
#   69. AUDIO LEVELS TESTS
#   70. VOICE FALLBACK
#   71. WELCOME HOME PHRASES
#   72. WELCOME HOME PHRASE TESTS
#   73. WELCOME HOME SPOKEN TRIGGER
#   74. WELCOME HOME SPOKEN TRIGGER HELPERS
#   75. WELCOME HOME SPOKEN TRIGGER TESTS
#   76. CLAP DETECTOR
#   77. CLAP DETECTOR SYNTHETIC AUDIO
#   78. CLAP DETECTOR TESTS
#   79. CLAP WAKE LOOP HELPERS
#   80. CLAP WAKE LOOP TESTS
#   81. SPOKEN ANSWER BUDGET TESTS
#   82. SPEECH NARRATION TESTS
#   83. PAGE UPDATES AND PUSH-TO-TALK HANDOFF MARKS
#   84. INPUT CLIPPING
#   85. SPEECH SANITIZER TESTS
#   86. SPEECH VERBOSITY TESTS
#   87. VOICE PICKER
#   88. NARRATION STREAM LIFECYCLE TESTS
#   89. ON-PC SPEECH ENGINE
#   90. TALKING TO A RUNNING TASK
#   91. HEY MIST
# ============================================================

"""Wake word, push-to-talk, voice turns, voice timing and diagnostics."""

import threading
from types import SimpleNamespace
import json
import wave
import re
import time
import os
import struct
import sys

import pytest
import speech_recognition as sr

from core.config import (
    WAKE_ENERGY_MAX,
    WAKE_ENERGY_MIN,
    wake_clips_enabled,
    esc,
)
import core.api as api_mod
from core import stt as stt_mod
from core.api import Api, _StoppableStream
from core.tts import WakeCalibration, VoiceTimer
from confirm_helpers import bind_confirmation
from core import config, live_state
from test_api import HTML, _run_page, _script, needs_node
from test_planner import CHAT, _finish, _routing_api


# ============================================================
# LISTENING LOOP
# ============================================================

# The always-on loop listens only for the Welcome home phrase and double
# claps; there is no general wake word (voice commands go through Talk).
# Its shared internals stay pinned below: calibration, clip counting and
# saving, the mic lock, push-to-talk yielding.


def test_the_general_wake_word_is_gone():
    for name in ("WAKE_WORDS", "WAKE_WORD_ALTERNATIVES", "fuzzy_wake", "strip_wake_prefix"):
        assert not hasattr(config, name), name
    for name in ("_on_wake", "_conversation_loop", "_is_end_of_conversation"):
        assert not hasattr(Api, name), name
    assert "handleWakeWordDetected" not in HTML


# ==========================================================================
# moved from tests/test_wake_calibration.py
# Wake-loop segmentation settings and the re-calibration schedule.
# ==========================================================================


# ============================================================
# WAKE WORD HELPERS (3)
# ============================================================

def _cal():
    return WakeCalibration(low=60, high=1500, idle_s=90, max_failures=3, retry_s=30)


# -- schedule (pure) ----------------------------------------------------------


# ============================================================
# WAKE WORD TESTS (3)
# ============================================================

def test_band_edges_leave_room_for_real_calibrations():
    # Real rooms calibrated at 217 and 668; neither may be clamped.
    assert WAKE_ENERGY_MIN <= 217 and 668 < WAKE_ENERGY_MAX


def test_startup_calibration_is_due_first():
    cal = _cal()
    assert cal.due(0) == "startup"
    assert cal.calibrated(300, 0) == 300
    assert cal.due(1) is None


def test_idle_triggers_recalibration_and_clips_reset_the_clock():
    cal = _cal()
    cal.calibrated(300, 0)
    assert cal.due(89) is None
    cal.heard(True, 80)
    assert cal.due(169) is None
    assert cal.due(170) == "idle 90s"


def test_three_untranscribed_clips_in_a_row_force_recalibration():
    cal = _cal()
    cal.calibrated(300, 0)
    cal.heard(False, 1)
    cal.heard(False, 2)
    cal.heard(True, 3)        # a transcription resets the streak
    cal.heard(False, 4)
    cal.heard(None, 5)        # a network error neither counts nor resets
    cal.heard(False, 6)
    assert cal.due(7) is None
    cal.heard(False, 8)
    assert cal.due(9) == "3 untranscribed clips"
    cal.calibrated(300, 9)
    assert cal.due(10) is None


def _noise_recal(cal, t):
    for k in range(3):
        cal.heard(False, t + k * 0.1)
    assert cal.due(t + 1) == "3 untranscribed clips"


def test_untranscribed_clips_never_lower_the_threshold_below_the_floor():
    cal = _cal()
    assert cal.calibrated(245, 0) == 245                     # startup (real log)
    _noise_recal(cal, 10)
    assert cal.calibrated(311, 11) == 311                    # raising is free
    seen = []
    for t in (20, 30, 40, 50, 60, 70):                       # the real log fell to 186
        _noise_recal(cal, t)
        seen.append(cal.calibrated(150, t + 1))
        assert "held at" in cal.note and "75% of startup 245" in cal.note
    assert seen[0] == pytest.approx(311 * 0.9)                # slow: at most 10% a step
    assert all(b <= a for a, b in zip(seen, seen[1:]))
    assert min(seen) == pytest.approx(245 * 0.75) and cal.due(72) is None  # floor, no retry


def test_idle_recalibration_and_a_higher_reading_are_not_held():
    cal = _cal()
    cal.calibrated(245, 0)
    assert cal.due(90) == "idle 90s"
    assert cal.calibrated(120, 90) == 120 and cal.note == ""  # a quiet room may go lower
    _noise_recal(cal, 100)
    assert cal.calibrated(400, 101) == 400 and cal.note == ""


def test_the_wake_loop_counts_clips_sent_and_logs_every_tenth(capsys):
    api = Api.__new__(Api)
    for _ in range(25):
        api._count_wake_clip()
    out = capsys.readouterr().out
    assert out.count("clips sent this session") == 2
    assert "[Wake] 10 clips sent this session" in out and "[Wake] 20 clips sent" in out
    api.wake_word_active = True
    api._wake_lock = __import__("threading").Lock()
    api._wake_enabled = __import__("threading").Event()
    api.stop_wake_word_detection()
    assert "[Wake] 25 clips sent this session" in capsys.readouterr().out
    api.stop_wake_word_detection()                           # already off: no second line
    assert capsys.readouterr().out == ""


def test_the_wake_loop_counts_before_each_speech_to_text_call():
    import inspect

    src = inspect.getsource(Api._wake_clip_text)
    assert src.index("self._count_wake_clip()") < src.index("stt.transcribe(rec, audio)")
    assert "cal.note" in inspect.getsource(Api._set_wake_threshold)


@pytest.mark.parametrize("measured,expected", [(5, 60), (5000, 1500)])
def test_out_of_band_is_clamped_and_retried_once(measured, expected):
    cal = _cal()
    assert cal.calibrated(measured, 0) == expected
    assert cal.due(29) is None
    assert cal.due(30) == "threshold out of band"
    # Still out of band on the retry: keep the clamped value, no retry chain.
    assert cal.calibrated(measured, 30) == expected
    assert cal.due(59) is None
    assert cal.due(119) is None
    assert cal.due(120) == "idle 90s"


def test_failed_calibration_waits_for_idle_instead_of_looping():
    cal = _cal()
    cal.failed(0)
    assert cal.due(1) is None
    assert cal.due(90) == "idle 90s"


# -- the real wake loop with a fake recognizer/microphone --------------------


# ============================================================
# WAKE WORD MIC
# ============================================================

class _WakeWordMic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ============================================================
# WAKE WORD MAKE API
# ============================================================

def _make_api(monkeypatch, transcripts, calibration_values):
    """transcripts: per listen, a str or an exception to raise. When they run
    out, the loop is shut down."""
    api = Api.__new__(Api)
    api._wake_shutdown = threading.Event()
    api._wake_enabled = threading.Event()
    api._wake_enabled.set()
    api._mic_lock = threading.Lock()
    api._agent_lock = threading.Lock()
    api._conversation_lock = threading.Lock()
    api.microphone = _WakeWordMic()
    api.tts = SimpleNamespace(speaking=False, wait_until_done=lambda timeout=None: None)
    api._wait_for_tts = lambda timeout=None: True

    queue = list(transcripts)
    cal_values = list(calibration_values)

    class FakeRec:
        def __init__(self):
            self.energy_threshold = 300
            self.dynamic_energy_threshold = True
            self.pause_threshold = 0.8
            self.non_speaking_duration = 0.5
            self.calibrations = 0
            self.thresholds_at_recognize = []
            api.rec = self

        def adjust_for_ambient_noise(self, src, duration=1):
            self.calibrations += 1
            self.energy_threshold = cal_values.pop(0) if cal_values else 300

        def listen(self, src, timeout=None, phrase_time_limit=None):
            return sr.AudioData(b"\x00\x00" * 1600, 16000, 2)

        def recognize_google(self, audio):
            self.thresholds_at_recognize.append(self.energy_threshold)
            if not queue:
                api._wake_shutdown.set()
                raise sr.UnknownValueError()
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    monkeypatch.setattr(api_mod.sr, "Recognizer", FakeRec)
    monkeypatch.setattr(api_mod, "wake_clips_enabled", lambda: False)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    return api


# ============================================================
# WAKE WORD TESTS (4)
# ============================================================

def test_wake_loop_uses_fixed_threshold_and_keeps_trailing_audio(monkeypatch):
    api = _make_api(monkeypatch, [], [300])
    api._google_wake_loop()
    assert api.rec.dynamic_energy_threshold is False
    assert api.rec.pause_threshold == 0.8
    assert api.rec.non_speaking_duration == api.rec.pause_threshold


def test_wake_loop_recalibrates_after_three_untranscribed_clips(monkeypatch):
    noise = sr.UnknownValueError
    api = _make_api(monkeypatch, [noise(), noise(), noise()], [200, 450])
    api._google_wake_loop()
    assert api.rec.calibrations == 2                 # startup + recalibration
    assert api.rec.thresholds_at_recognize == [200, 200, 200, 450]


@pytest.mark.parametrize("measured,expected", [(5, WAKE_ENERGY_MIN),
                                                (50000, WAKE_ENERGY_MAX)])
def test_wake_loop_clamps_out_of_band_calibration(monkeypatch, measured, expected):
    api = _make_api(monkeypatch, [], [measured])
    api._google_wake_loop()
    assert api.rec.thresholds_at_recognize == [expected]


def test_wake_loop_never_calibrates_while_mic_lock_is_held(monkeypatch):
    api = _make_api(monkeypatch, [], [300])
    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 3:
            api._wake_shutdown.set()

    monkeypatch.setattr(api_mod.time, "sleep", fake_sleep)
    api._mic_lock.acquire()          # a conversation listen owns the mic
    try:
        api._google_wake_loop()
    finally:
        api._mic_lock.release()
    assert api.rec.calibrations == 0


def test_wake_loop_never_calibrates_over_tts(monkeypatch):
    api = _make_api(monkeypatch, [], [300])
    api.tts.speaking = True
    waits = []

    def still_speaking(timeout=None):
        waits.append(timeout)
        if len(waits) >= 3:
            api._wake_shutdown.set()
        return False

    api._wait_for_tts = still_speaking
    api._google_wake_loop()
    assert api.rec.calibrations == 0


# ==========================================================================
# moved from tests/test_wake_clips.py
# Opt-in wake clip capture (MISTAI_WAKE_SAVE_CLIPS) for the wake harness.
# ==========================================================================


# ============================================================
# WAKE WORD HELPERS (4)
# ============================================================

def _wake_word_audio(seconds=0.5, rate=16000, width=2):
    return sr.AudioData(b"\x00\x01" * int(rate * seconds), rate, width)


# ============================================================
# WAKE WORD TESTS (5)
# ============================================================

def test_clip_saving_is_off_by_default(monkeypatch):
    monkeypatch.delenv("MISTAI_WAKE_SAVE_CLIPS", raising=False)
    assert wake_clips_enabled() is False
    monkeypatch.setenv("MISTAI_WAKE_SAVE_CLIPS", "1")
    assert wake_clips_enabled() is True


def test_clip_seconds():
    assert Api._clip_seconds(_wake_word_audio(0.5)) == 0.5


def test_saved_clip_has_wav_and_sidecar(tmp_path):
    audio = _wake_word_audio(0.5)
    Api._save_wake_clip(audio, "hey miss", 668.4, 0.5, directory=str(tmp_path))

    (meta_path,) = tmp_path.glob("*.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta == {
        "wav": meta_path.stem + ".wav",
        "transcript": "hey miss",
        "energy_threshold": 668.4,
        "clip_seconds": 0.5,
    }
    with wave.open(str(tmp_path / meta["wav"]), "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 8000)


def test_untranscribed_clip_records_error_type_only(tmp_path):
    Api._save_wake_clip(_wake_word_audio(), None, 217, 0.5, error="RequestError",
                        directory=str(tmp_path))
    (meta_path,) = tmp_path.glob("*.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["transcript"] == "untranscribed"
    assert meta["error"] == "RequestError"


def test_save_failure_never_raises(tmp_path, capsys):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    Api._save_wake_clip(_wake_word_audio(), "mist", 300, 0.5, directory=str(blocker))
    assert "Could not save clip" in capsys.readouterr().out


# ============================================================
# VOICE TIMING
# ============================================================

# [VoiceTiming] and [MicCompete] diagnostics: durations and counts only,
# never transcript content, and no change to what the voice path does.


# ============================================================
# VOICE TIMING HELPERS
# ============================================================

VOICE_TIMING_SECRET_WORDS = ("open", "banking", "password")   # never in a diagnostic line


def _timer(lines, times):
    it = iter(times)
    return VoiceTimer(clock=lambda: next(it), log=lines.append)


def _diag(lines):
    return [l for l in lines if l.startswith(("[VoiceTiming]", "[MicCompete]"))]


# -- VoiceTimer ---------------------------------------------------------------


# ============================================================
# VOICE TIMING TESTS
# ============================================================

def test_marks_log_delta_and_total_and_end_closes_the_turn():
    lines = []
    t = _timer(lines, [10.0, 10.5, 12.0, 13.0])
    t.start("wake")                      # 10.0
    t.mark("wake_heard")                 # 10.5
    t.mark("ack_done", end=True)         # 12.0
    t.mark("first_step")                 # inactive: no clock read, no line
    assert lines == [
        "[VoiceTiming] wake: wake_heard +0.50s (total 0.50s)",
        "[VoiceTiming] wake: ack_done +1.50s (total 2.00s)",
    ]
    assert not t.active


def test_start_accepts_an_earlier_t0():
    lines = []
    t = _timer(lines, [5.0])
    t.start("wake", t0=3.0)
    t.mark("wake_heard")
    assert lines == ["[VoiceTiming] wake: wake_heard +2.00s (total 2.00s)"]


# -- _listen_once -------------------------------------------------------------


# ============================================================
# VOICE TIMING MIC
# ============================================================

class _VoiceTimingMic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ============================================================
# VOICE TIMING LISTEN API
# ============================================================

def _listen_api(lines, recognize):
    api = Api.__new__(Api)
    api._mic_lock = threading.Lock()
    api._listen_waiting = threading.Event()
    api.microphone = _VoiceTimingMic()
    api.voice_timer = VoiceTimer(log=lines.append)
    seen = {}

    class Rec:
        def adjust_for_ambient_noise(self, src, duration=1):
            seen["waiting_while_listening"] = api._listen_waiting.is_set()

        def listen(self, src, timeout=None, phrase_time_limit=None):
            seen["timeout"] = timeout
            return object()

        def recognize_google(self, audio):
            return recognize()

    api.recognizer = Rec()
    return api, seen


# ============================================================
# VOICE TIMING TESTS (2)
# ============================================================

def test_listen_once_marks_each_phase_without_content(capsys):
    lines = []
    api, seen = _listen_api(lines, lambda: "open my banking password")
    api.voice_timer.start("followup")

    assert api._listen_once(timeout=5) == "open my banking password"
    names = [l.split(": ", 1)[1].split(" +")[0] for l in lines]
    assert names == ["mic_acquired", "listen_start", "speech_end", "stt_done"]
    assert seen == {"waiting_while_listening": True, "timeout": 5}
    assert not api._listen_waiting.is_set()
    assert not any(w in l for l in lines for w in VOICE_TIMING_SECRET_WORDS)


def test_failed_listen_ends_the_turn_with_the_exception_type_only():
    lines = []

    def fail():
        raise sr.UnknownValueError("open my banking password")

    api, _ = _listen_api(lines, fail)
    api.voice_timer.start("followup")
    assert api._listen_once(timeout=5) is None
    assert "listen_failed (UnknownValueError)" in lines[-1]
    assert not api.voice_timer.active
    assert not api._listen_waiting.is_set()
    assert not any(w in l for l in lines for w in VOICE_TIMING_SECRET_WORDS)


# -- wake loop ----------------------------------------------------------------


# ============================================================
# VOICE TIMING WAKE API
# ============================================================

def _wake_api(monkeypatch, transcripts, during_recognize=None):
    api = Api.__new__(Api)
    api._wake_shutdown = threading.Event()
    api._wake_enabled = threading.Event()
    api._wake_enabled.set()
    api._mic_lock = threading.Lock()
    api._agent_lock = threading.Lock()
    api._conversation_lock = threading.Lock()
    api._listen_waiting = threading.Event()
    api.microphone = _VoiceTimingMic()
    api.tts = SimpleNamespace(speaking=False, wait_until_done=lambda timeout=None: None)
    api._wait_for_tts = lambda timeout=None: True
    queue = list(transcripts)

    class FakeRec:
        def __init__(self):
            self.energy_threshold = 300

        def adjust_for_ambient_noise(self, src, duration=1):
            pass

        def listen(self, src, timeout=None, phrase_time_limit=None):
            return sr.AudioData(b"\x00\x00" * 1600, 16000, 2)

        def recognize_google(self, audio):
            if during_recognize:
                during_recognize(api)
            if not queue:
                api._wake_shutdown.set()
                raise sr.UnknownValueError()
            return queue.pop(0)

    monkeypatch.setattr(api_mod.sr, "Recognizer", FakeRec)
    monkeypatch.setattr(api_mod, "wake_clips_enabled", lambda: False)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    return api


# ============================================================
# VOICE TIMING TESTS (3)
# ============================================================

def test_clip_transcribed_while_a_listen_waits_is_logged_without_content(monkeypatch, capsys):
    api = _wake_api(monkeypatch, ["open my banking password"],
                    during_recognize=lambda a: a._listen_waiting.set())
    api._google_wake_loop()
    compete = [l for l in capsys.readouterr().out.splitlines() if "[MicCompete]" in l]
    assert compete[0] == (
        "[MicCompete] Wake loop handled a clip (4 words) while a _listen_once "
        "was waiting for the mic; outcome: dropped (not the phrase)"
    )
    assert "outcome: untranscribed" in compete[1]
    assert not any(w in l for l in compete for w in VOICE_TIMING_SECRET_WORDS)


def test_no_compete_log_when_nothing_is_listening(monkeypatch, capsys):
    api = _wake_api(monkeypatch, ["open my banking password"])
    api._google_wake_loop()
    assert "[MicCompete]" not in capsys.readouterr().out


def test_a_spoken_mist_command_starts_nothing(monkeypatch):
    """"Mist, open Notepad" heard by the listening loop: no voice turn, no
    conversation, nothing reaches ask_mistai (voice commands go through Talk)."""
    api = _wake_api(monkeypatch, ["hey mist open notepad", "mist open calculator"])
    lines, asked = [], []
    api.voice_timer = VoiceTimer(log=lines.append)
    api.ask_mistai = lambda *a, **k: asked.append(a)
    api._google_wake_loop()
    assert lines == [] and asked == [] and not api._conversation_lock.locked()


# -- ask_mistai ---------------------------------------------------------------

@pytest.mark.parametrize("mode", ["voice", "text"])
def test_router_and_first_step_are_marked_in_voice_mode_only(monkeypatch, mode):
    from test_planner import _routing_api

    api = _routing_api(monkeypatch, '{"route": "task", "reply": ""}')
    lines = []
    api.voice_timer = VoiceTimer(log=lines.append)
    api.voice_timer.start("wake")
    Api.ask_mistai(api, "open my banking password", input_mode=mode)
    on_step = api.agent.callbacks["on_step"]
    on_step(1, "open_app", "notepad", "")
    on_step(2, "type_text", "secret", "")
    api.agent.callbacks["on_done"]({"success": True, "steps": 2})

    names = [l.split(": ", 1)[1].split(" +")[0] for l in lines]
    assert names == (["router_start", "router_done", "first_step"] if mode == "voice" else [])
    assert not any(w in l for l in lines for w in VOICE_TIMING_SECRET_WORDS)


# -- AgentLoop: first_step before any gate; a confirmation listen is its own turn ----


# ============================================================
# VOICE TIMING LOOP MARKS
# ============================================================

def _loop_marks(monkeypatch, replies, mode="voice", answers=("yes",)):
    """One phase through the real AgentLoop with a "wake" turn open. The
    on_step callback marks first_step as Api._on_step does. Returns
    [(label, mark)] in log order."""
    import json
    from core.agent import AgentLoop
    from core.tools import SPECS

    lines, answers = [], list(answers)
    replies = iter(json.dumps(r) for r in replies)
    timer = VoiceTimer(log=lines.append)
    api = SimpleNamespace(
        task_memory=SimpleNamespace(get_hints_for_task=lambda _t: []),
        _stop_requested=threading.Event(),
        live=SimpleNamespace(snapshot={"open_apps": [], "screen_resolution": (1, 1)}),
        api_manager=SimpleNamespace(get_headers=lambda: {},
                                    get_api_url=lambda: "https://example.invalid/a",
                                    get_fallback_url=lambda: "https://example.invalid/b"),
        tools=SimpleNamespace(specs=SPECS, get=lambda n: SPECS[n],
                              requires_confirmation=lambda a, *_x, **_k: a == "quick_message"),
        executor=SimpleNamespace(run=lambda a, p: SimpleNamespace(
            action=a, parameter="", success=True, detail="", verified=None,
            escalate_to_user=False, reliability_note=lambda: "", escalated_from="")),
        memory=SimpleNamespace(add_action=lambda *a: None),
        _resolve_path_placeholders=lambda p: p,
        speak=lambda _t, **_k: None,
        tts=SimpleNamespace(speaking=False),
        _normalize_utterance=lambda t: " ".join(str(t or "").lower().split()),
        _VOICE_STOP_WORDS={"stop"},
        _last_opened_app="",
        voice_timer=timer,
    )
    api._voice_start = lambda label, t0=None: Api._voice_start(api, label, t0)
    api._voice_mark = lambda name, end=False: Api._voice_mark(api, name, end)

    def listen(timeout=10):                       # the real one's marks
        api._voice_mark("mic_acquired")
        api._voice_mark("stt_done")
        return answers.pop(0) if answers else None

    api._listen_once = listen
    api._get_text_answer = lambda _q, timeout=60: answers.pop(0) if answers else None

    def on_step(_n, _a, _p, _s):
        if mode == "voice":
            api._voice_mark("first_step", end=True)

    monkeypatch.setattr("core.agent.requests.post", lambda *_a, **_k: SimpleNamespace(
        ok=True, status_code=200, json=lambda: {"response": next(replies)}))
    monkeypatch.setattr("core.agent.time.sleep", lambda _s: None)
    bind_confirmation(api)
    loop = AgentLoop(api, None)
    monkeypatch.setattr(loop, "_get_screen_context", lambda *a, **k: "screen")
    monkeypatch.setattr(loop, "_current_foreground_key", lambda: (1, "Discord"))
    timer.start("wake")
    loop._loop("open my banking password", "m", "none", mode, on_step)
    return [tuple(re.match(r"\[VoiceTiming\] (\w+): (\S+) \+", l).groups()) for l in lines]


# ============================================================
# VOICE TIMING HELPERS (2)
# ============================================================

DONE ={"action": "done", "speech": "ok"}
SEND = {"action": "quick_message", "parameter": "Discord|banking|password"}


# ============================================================
# VOICE TIMING TESTS (4)
# ============================================================

def test_the_first_step_ends_the_turn_once(monkeypatch):
    marks = _loop_marks(monkeypatch, [{"action": "open_app", "parameter": "notepad"}, DONE])
    assert marks == [("wake", "first_step")]


def test_a_first_step_confirmation_listen_is_its_own_turn(monkeypatch):
    marks = _loop_marks(monkeypatch, [SEND, DONE])
    assert marks == [("wake", "first_step"),
                     ("confirm", "mic_acquired"), ("confirm", "stt_done"),
                     ("confirm", "answered")]


def test_every_confirmation_listen_starts_a_fresh_turn(monkeypatch):
    marks = _loop_marks(monkeypatch, [{"action": "open_app", "parameter": "discord"},
                                      SEND, {**SEND, "parameter": "Discord|banking|open"},
                                      DONE], answers=("yes", "yes"))
    assert marks == [("wake", "first_step")] + [
        ("confirm", "mic_acquired"), ("confirm", "stt_done"), ("confirm", "answered")] * 2


def test_no_marks_in_text_mode(monkeypatch):
    assert _loop_marks(monkeypatch, [SEND, DONE], mode="text") == []


# ============================================================
# PUSH TO TALK
# ============================================================

# Push-to-talk (Api.push_to_talk): one press, one voice command, no wake word.
#
# Stubbed recognizer and microphone only: no audio device, no STT, no network.
# The turn's thread runs inline (threading.Thread is replaced) unless a test
# needs it to block.


# ============================================================
# PUSH TO TALK INLINE THREAD
# ============================================================

class _InlineThread:
    def __init__(self, target=None, daemon=None, name=None, args=()):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


# ============================================================
# PUSH TO TALK PTT API
# ============================================================

def _ptt_api(monkeypatch, heard="open my banking password", inline=True):
    """An Api with a stubbed mic/recognizer; heard is a string, None (silence)
    or an exception to raise from recognize_google -- or a list of those, one
    per listen (the last one repeats)."""
    script = list(heard) if isinstance(heard, list) else [heard]
    if inline:
        monkeypatch.setattr(api_mod.threading, "Thread", _InlineThread)
    api = Api.__new__(Api)
    api._agent_lock = threading.Lock()
    api._conversation_lock = threading.Lock()
    api._mic_lock = threading.Lock()
    api._listen_waiting = threading.Event()
    api._ptt_waiting = threading.Event()
    api.microphone = _VoiceTimingMic()
    api.events = []          # everything the turn does, in order
    api.asked = []
    profile = {"user_gender": "female"}
    api.memory = SimpleNamespace(get_profile=lambda k, d=None: profile.get(k, d),
                                 set_profile=profile.__setitem__)
    api.profile = profile
    api.tts = SimpleNamespace(interrupt=lambda: api.events.append("tts.interrupt"),
                              say=lambda *a, **k: api.events.append("tts.say"),
                              set_gender=lambda g: None)
    api._notify_js = lambda js: api.events.append(js)

    class Rec:
        """Push-to-talk's recognizer: each listen records its settings."""
        pause_threshold, non_speaking_duration = 0.8, 0.5     # sr.Recognizer defaults

        def adjust_for_ambient_noise(self, src, duration=1):
            api.events.append(f"adjust {duration}s (ptt_waiting={api._ptt_waiting.is_set()})")

        def listen(self, src, timeout=None, phrase_time_limit=None):
            api.events.append(f"listen timeout={timeout} limit={phrase_time_limit} "
                              f"pause={self.pause_threshold}")
            self.now = script.pop(0) if len(script) > 1 else script[0]
            if self.now is None:
                raise sr.WaitTimeoutError("listening timed out")
            return object()

        def recognize_google(self, audio):
            if isinstance(self.now, Exception):
                raise self.now
            return self.now

    class Shared:
        """The shared recognizer: push-to-talk must never use it."""
        def __getattr__(self, name):
            api.events.append(f"shared recognizer used: {name}")
            raise AssertionError("push-to-talk used the shared recognizer")

    api.ptt_recognizer = Rec()
    api.recognizer = Shared()

    def ask(message, model=None, gender=None, input_mode="text"):
        api.events.append("ask_mistai")
        api.asked.append((message, gender, input_mode, api._ptt_waiting.is_set(),
                          api._conversation_lock.locked()))
        return {"success": True}

    api.ask_mistai = ask
    return api


# ============================================================
# PUSH TO TALK HELPERS
# ============================================================

def _states(api):
    return [e for e in api.events if e.startswith("handleListenState")]


# ============================================================
# PUSH TO TALK TESTS
# ============================================================

def test_a_press_listens_once_and_runs_the_normal_voice_turn(monkeypatch, capsys):
    api = _ptt_api(monkeypatch, heard="open my banking password")
    assert api.push_to_talk() == {"success": True}
    assert api.events == [
        "tts.interrupt",                                  # Mist stops talking first
        'handleListenState("waiting","")',
        'handleListenState("listening","")',              # only once the mic is open
        "listen timeout=6 limit=30 pause=2.0",            # push-to-talk's own settings
        'handleListenState("idle","")',
        'handleVoiceTurn("open my banking password")',    # the chat turn (Stage 3)
        "ask_mistai",
        'handleVoiceReply(true,"",0,"")',
    ]
    # The words as heard, saved gender, voice mode; the mic flag is already
    # clear but the turn still owns the conversation lock while the task runs.
    assert api.asked == [("open my banking password", "female", "voice", False, True)]
    assert not api._ptt_waiting.is_set() and not api._conversation_lock.locked()
    assert not any(w in capsys.readouterr().out for w in VOICE_TIMING_SECRET_WORDS)


def test_sir_or_maam_in_the_command_sets_the_gender(monkeypatch):
    api = _ptt_api(monkeypatch, heard="open notepad sir")
    api.push_to_talk()
    assert api.asked[0][:3] == ("open notepad sir", "male", "voice")
    assert api.profile["user_gender"] == "male"


# ============================================================
# PUSH TO TALK HELPERS (2)
# ============================================================

NOTHING = 'handleListenState("idle","Didn\\\'t catch that")'


def _listens(api):
    return [e.split(" limit=")[0] for e in api.events if e.startswith("listen timeout=")]


# ============================================================
# PUSH TO TALK TESTS (2)
# ============================================================

@pytest.mark.parametrize("heard, listens", [
    (None, 1), (sr.UnknownValueError(), 1), ("", 1), ("   ", 1),
])
def test_no_words_shows_a_status_line_and_runs_nothing(monkeypatch, heard, listens):
    api = _ptt_api(monkeypatch, heard=heard)
    assert api.push_to_talk() == {"success": True}
    assert _states(api)[-1] == NOTHING
    assert api.asked == []
    assert len(_listens(api)) == listens
    assert "tts.say" not in api.events                   # a status line, not spoken
    assert not api._ptt_waiting.is_set() and not api._conversation_lock.locked()


def test_a_spoken_mist_prefix_is_not_special_any_more(monkeypatch):
    """No wake-word handling in Talk: the words go on as heard, one listen."""
    api = _ptt_api(monkeypatch, heard=["hey mist", "open notepad"])
    api.push_to_talk()
    assert _listens(api) == ["listen timeout=6"]
    assert [a[0] for a in api.asked] == ["hey mist"]


@pytest.mark.parametrize("heard", [None, "open notepad"], ids=["silence", "a command"])
def test_a_press_never_listens_twice(monkeypatch, heard):
    api = _ptt_api(monkeypatch, heard=[heard, "should never be heard"])
    api.push_to_talk()
    assert _listens(api) == ["listen timeout=6"]


def test_the_listening_loop_stays_off_the_mic_through_the_listen(monkeypatch):
    api = _ptt_api(monkeypatch, heard=["open notepad"])
    flags = []
    real = api._listen_once

    def listen(**kw):
        flags.append(api._ptt_waiting.is_set())           # set before each listen...
        out = real(**kw)
        flags.append(api._ptt_waiting.is_set())           # ...and still set after it
        return out

    api._listen_once = listen
    api.push_to_talk()
    assert flags == [True, True]
    assert api.asked[0][3] is False                       # cleared after the listen


@pytest.mark.parametrize("state, message", [
    ("stopping", "Mist is stopping. Try again in a moment."),
    ("question", "Answer the question on screen first."),
    ("answering", "Answer the question on screen first."),
    ("listening", "Answer the question on screen first."),
])
def test_refused_without_touching_the_mic_while_a_task_stops_or_asks(monkeypatch, state, message):
    """A press during a task talks to it (TALKING TO A RUNNING TASK), except
    while it is ending or waits for an answer: never an answer by accident."""
    api = _task_api(monkeypatch)
    {"stopping": api._stop_requested, "question": threading.Event(),
     "answering": api._awaiting_text_answer, "listening": api._listen_waiting}[state].set()
    api._question_open = state == "question"
    assert api.push_to_talk() == {"success": False, "error": "busy", "message": message}
    assert not api._task_pause.blocks("input")
    # The press still cuts Mist's speech off; the mic is never touched.
    assert api.events == ["tts.interrupt"] and not api._conversation_lock.locked()


def test_refused_while_a_conversation_is_active(monkeypatch):
    api = _ptt_api(monkeypatch)
    api._conversation_lock.acquire()          # e.g. a wake conversation
    assert api.push_to_talk() == {"success": False, "error": "listening",
                                  "message": "Already listening."}
    assert api.events == ["tts.interrupt"]
    assert api._conversation_lock.locked()    # still the wake conversation's


@pytest.mark.parametrize("where", ["listen", "ask"])
def test_the_lock_and_flag_are_released_on_every_exception(monkeypatch, capsys, where):
    api = _ptt_api(monkeypatch)

    def boom(*_a, **_k):
        raise RuntimeError("open my banking password")

    if where == "listen":
        api._listen_once = boom
    else:
        api.ask_mistai = boom
    api.push_to_talk()
    assert not api._ptt_waiting.is_set() and not api._conversation_lock.locked()
    out = capsys.readouterr().out
    assert "[PushToTalk] Turn failed (RuntimeError)" in out
    assert not any(w in out for w in VOICE_TIMING_SECRET_WORDS)
    expected_idle = ('handleListenState("idle","")' if where == "ask"
                     else 'handleListenState("idle","Push-to-talk failed")')
    assert _states(api)[-1] == expected_idle
    assert api.push_to_talk() == {"success": True}      # usable again


def test_a_second_press_while_the_first_listens_stops_it(monkeypatch):
    api = _ptt_api(monkeypatch, inline=False)
    in_listen, finish = threading.Event(), threading.Event()
    real = api._listen_once

    def slow_listen(**kw):
        in_listen.set()
        finish.wait(5)
        return real(**kw)

    api._listen_once = slow_listen
    assert api.push_to_talk() == {"success": True}
    assert in_listen.wait(5)
    # Change 3b: a second press ends the listen (see test_ptt_second_press.py);
    # this stub's mic has no stream, so what was "heard" still runs.
    assert api.push_to_talk() == {"success": True, "stopped": True}
    assert api._ptt_stop.is_set()
    finish.set()
    for _ in range(100):
        if not api._conversation_lock.locked():
            break
        threading.Event().wait(0.02)
    assert not api._conversation_lock.locked() and len(api.asked) == 1
    assert not api._ptt_stop.is_set()                    # cleared when the turn ends


def test_thread_start_failure_releases_the_lock(monkeypatch):
    api = _ptt_api(monkeypatch)

    class NoThread:
        def __init__(self, **_k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(api_mod.threading, "Thread", NoThread)
    with pytest.raises(RuntimeError):
        api.push_to_talk()
    assert not api._conversation_lock.locked()


# -- _listen_once's optional callback ----------------------------------------------

def test_on_listening_is_optional_and_a_failing_callback_does_not_stop_the_listen(
        monkeypatch, capsys):
    api = _ptt_api(monkeypatch, heard="open notepad")
    api.recognizer = api.ptt_recognizer         # the shared path, with a working stub
    assert api._listen_once(timeout=3) == "open notepad"           # existing call form

    def bad():
        raise ValueError("nope")

    assert api._listen_once(timeout=3, on_listening=bad) == "open notepad"
    assert "[ListenOnce] on_listening failed (ValueError)" in capsys.readouterr().out


# -- the wake loop leaves the mic to a press -------------------------------------------


# ============================================================
# PUSH TO TALK RECORDING LOCK
# ============================================================

class _RecordingLock:
    """The wake loop's mic lock, recording whether a press was waiting at
    each attempt to take it."""

    def __init__(self, api):
        self._lock, self._api, self.takes = threading.Lock(), api, []

    def acquire(self, blocking=True):
        self.takes.append(self._api._ptt_waiting.is_set())
        if len(self.takes) > 50:              # a regression must fail, not hang
            self._api._wake_shutdown.set()
        return self._lock.acquire(blocking)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()


# ============================================================
# PUSH TO TALK TESTS (3)
# ============================================================

def test_wake_loop_does_not_take_the_mic_while_a_press_waits(monkeypatch):
    api = _wake_api(monkeypatch, ["hey mist open calculator"])
    api._ptt_waiting = threading.Event()
    api._ptt_waiting.set()
    api._mic_lock = lock = _RecordingLock(api)
    spins = []

    def sleep(_s):
        spins.append(1)
        if len(spins) == 5:          # the press finishes listening
            api._ptt_waiting.clear()

    monkeypatch.setattr(api_mod.time, "sleep", sleep)
    api._google_wake_loop()
    assert len(spins) >= 5                      # it waited while the press was on
    assert lock.takes and not any(lock.takes)   # never tried the mic meanwhile, then resumed


def test_wake_calibration_also_waits_for_a_press(monkeypatch):
    from core import tts as wake_calibration

    api = _wake_api(monkeypatch, [])
    api._ptt_waiting = threading.Event()
    api._ptt_waiting.set()
    api._mic_lock = lock = _RecordingLock(api)
    monkeypatch.setattr(wake_calibration.WakeCalibration, "due",
                        lambda self, now: "startup")       # always wants to calibrate
    spins = []

    def sleep(_s):
        spins.append(1)
        if len(spins) == 5:
            api._wake_shutdown.set()

    monkeypatch.setattr(api_mod.time, "sleep", sleep)
    api._google_wake_loop()
    assert len(spins) == 5 and lock.takes == []    # never touched the mic


def test_during_a_task_the_loop_leaves_the_mic_alone_and_sends_nothing(monkeypatch, capsys):
    """Welcome home never runs during a task, so the loop neither opens the
    mic nor sends a clip then (there is no spoken "stop" any more: Stop, a
    Talk press or the orb cut a task's speech)."""
    api = _wake_api(monkeypatch, ["stop"])
    api._ptt_waiting = threading.Event()
    api._mic_lock = lock = _RecordingLock(api)
    api._agent_lock.acquire()
    stopped, spins = [], []
    api.stop_current_task = lambda: stopped.append(1)

    def sleep(_s):
        spins.append(1)
        if len(spins) == 5:
            api._wake_shutdown.set()

    monkeypatch.setattr(api_mod.time, "sleep", sleep)
    api._google_wake_loop()
    assert lock.takes == [] and stopped == []
    assert "[Wake] Heard" not in capsys.readouterr().out


# ============================================================
# SECOND PRESS
# ============================================================

# A second press ends a push-to-talk listen early (Change 3b).
#
# The REAL SpeechRecognition listen() runs on a fake AudioSource whose stream
# plays scripted chunks (silence or speech); only recognize_google is stubbed.
# A press during the listen makes the stream proxy return b"" (the end of the
# stream): before any speech the turn ends quietly with no recognition call;
# after speech what was heard runs as usual. The stop event is cleared at the
# start and end of every turn. No audio device, no STT, no network.


# ============================================================
# SECOND PRESS HELPERS
# ============================================================

QUIET = b"\x00\x00" * 1024
LOUD = (6000).to_bytes(2, "little", signed=True) * 1024


# ============================================================
# SECOND PRESS STREAM
# ============================================================

class _Stream:
    """The real stream: plays `script` ("q" silence, "L" speech; then
    silence), calling `press()` during read number `press_at` (1-based)."""

    def __init__(self, script, press_at=None, press=None):
        self.script, self.press_at, self.press = list(script), press_at, press
        self.reads, self.closed = 0, False

    def read(self, size):
        self.reads += 1
        if self.press_at == self.reads:
            self.press()
        kind = self.script.pop(0) if self.script else "q"
        return LOUD if kind == "L" else QUIET

    def close(self):
        self.closed = True


# ============================================================
# SECOND PRESS MIC
# ============================================================

class _SecondPressMic(sr.AudioSource):
    """Like sr.Microphone: a fresh stream per `with`, and __exit__ closes
    whatever self.stream is (the proxy, during a press)."""
    CHUNK, SAMPLE_RATE, SAMPLE_WIDTH = 1024, 16000, 2

    def __init__(self, streams):
        self.streams, self.stream, self.opened, self.listened_on = list(streams), None, [], []

    def __enter__(self):
        self.stream = self.streams.pop(0)
        self.opened.append(self.stream)
        return self

    def __exit__(self, *a):
        try:
            self.stream.close()
        finally:
            self.stream = None


# ============================================================
# SECOND PRESS REC
# ============================================================

class _SecondPressRec(stt_mod.PressRecognizer):
    def __init__(self, heard, mic):
        super().__init__()
        self.heard, self.mic, self.recognized = list(heard), mic, 0
        self.energy_threshold, self.dynamic_energy_threshold = 300, False

    def listen(self, source, *a, **k):
        self.mic.listened_on.append(source.stream)
        return super().listen(source, *a, **k)

    def recognize_google(self, audio, **k):
        self.recognized += 1
        return self.heard.pop(0)


# ============================================================
# SECOND PRESS API
# ============================================================

def _second_press_api(monkeypatch, streams, heard=()):
    api = _ptt_api(monkeypatch)
    api.microphone = _SecondPressMic(streams)
    api.ptt_recognizer = _SecondPressRec(heard, api.microphone)
    api._ptt_stop = threading.Event()
    return api


# ============================================================
# SECOND PRESS HELPERS (2)
# ============================================================

def _second_press_press(api):
    """The second press, from inside the listen (as the UI would)."""
    def press():
        api.second_press = api.push_to_talk()
    return press


# -- before any speech: a quiet cancel -------------------------------------------------------


# ============================================================
# SECOND PRESS TESTS
# ============================================================

def test_a_stop_before_speech_ends_within_one_chunk_with_no_recognition(monkeypatch, capsys):
    api = _second_press_api(monkeypatch, [])
    stream = _Stream("qqqqqqqq", press_at=5, press=_second_press_press(api))
    api.microphone.streams = [stream]
    assert api.push_to_talk() == {"success": True}
    assert api.second_press == {"success": True, "stopped": True}
    assert stream.reads == 5                          # nothing read after the press
    assert api.ptt_recognizer.recognized == 0         # no speech-recognition call
    assert api.asked == []
    assert NOTHING not in _states(api)                # no "Didn't catch that"
    assert _states(api)[-1] == 'handleListenState("idle","")'
    assert "[PushToTalk] Stopped before any speech (cancelled)" in capsys.readouterr().out
    assert not api._ptt_stop.is_set() and not api._conversation_lock.locked()


def test_the_proxy_wraps_the_listen_and_closes_the_real_stream(monkeypatch):
    api = _second_press_api(monkeypatch, [])
    stream = _Stream("qqq", press_at=2, press=_second_press_press(api))
    api.microphone.streams = [stream]
    api.push_to_talk()
    listened = api.microphone.listened_on[0]
    assert isinstance(listened, _StoppableStream)     # listen() read through the proxy
    assert stream.closed and api.microphone.stream is None


def test_the_proxy_alone(monkeypatch):
    stop, closed = threading.Event(), []
    real = _Stream("LqL")
    real.close = lambda: closed.append(True)
    rec = sr.Recognizer()
    rec.energy_threshold = 300
    p = _StoppableStream(real, stop, rec, 2)
    assert p.read(1024) == LOUD and p.speech is True
    stop.set()
    assert p.read(1024) == b"" and p.read(1024) == b"" and real.reads == 1
    p.close()
    assert closed == [True]


# -- after speech: what was heard runs ------------------------------------------------------

def test_a_stop_after_speech_sends_what_was_heard(monkeypatch):
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    stream = _Stream("qqLLLLLLLL", press_at=8, press=_second_press_press(api))
    api.microphone.streams = [stream]
    api.push_to_talk()
    assert api.second_press["stopped"] is True
    assert stream.reads == 8                          # ended at the press, not by a pause
    assert api.ptt_recognizer.recognized == 1
    assert [a[0] for a in api.asked] == ["open notepad"]
    assert not api._ptt_stop.is_set()


def test_without_a_press_the_listen_ends_by_the_pause(monkeypatch):
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    stream = _Stream("qqLLLLLLLL")
    api.microphone.streams = [stream]
    api.push_to_talk()
    pause_chunks = int(2.0 / (1024 / 16000))          # PTT_PAUSE_THRESHOLD of silence
    assert stream.reads > 10 + pause_chunks
    assert [a[0] for a in api.asked] == ["open notepad"]


# -- the stop never leaks -------------------------------------------------------------------

def test_a_stale_stop_is_cleared_when_a_turn_starts(monkeypatch):
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    stream = _Stream("qqLLLLLL")
    api.microphone.streams = [stream]
    api._ptt_stop.set()                               # left over from anywhere
    api.push_to_talk()
    assert stream.reads > 8                           # the listen was not cut short
    assert [a[0] for a in api.asked] == ["open notepad"]


def test_one_press_never_reaches_the_next_turn(monkeypatch):
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    first = _Stream("qqq", press_at=2, press=_second_press_press(api))
    second = _Stream("qqLLLLLL")
    api.microphone.streams = [first, second]
    api.push_to_talk()                                # cancelled
    assert not api._ptt_stop.is_set()
    api.push_to_talk()                                # a new turn listens normally
    assert second.reads > 8 and [a[0] for a in api.asked] == ["open notepad"]


def test_the_stop_is_cleared_even_when_the_turn_fails(monkeypatch):
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    stream = _Stream("qqLLLLLLLL", press_at=5, press=_second_press_press(api))
    api.microphone.streams = [stream]

    def boom(*a, **k):
        raise RuntimeError("ask failed")

    api.ask_mistai = boom
    api.push_to_talk()
    assert not api._ptt_stop.is_set() and not api._conversation_lock.locked()


# -- other presses keep today's refusals ----------------------------------------------------

def test_a_press_during_a_wake_conversation_is_still_refused(monkeypatch):
    api = _second_press_api(monkeypatch, [])
    api._conversation_lock.acquire()                  # the wake conversation holds it
    assert api.push_to_talk() == {"success": False, "error": "listening",
                                  "message": "Already listening."}
    assert not api._ptt_stop.is_set()


def test_a_press_after_the_listen_ended_is_refused_as_before(monkeypatch):
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    api.microphone.streams = [_Stream("qqLLLLLLLL")]
    seen = []

    def ask(message, model=None, gender=None, input_mode="text"):
        seen.append(api.push_to_talk())               # the listen is over: not a stop
        api._agent_lock.acquire()                     # and once the task asks something
        api._stop_requested, api._question_open = threading.Event(), True
        api._awaiting_text_answer, api._task_pause = threading.Event(), live_state.TaskPause()
        seen.append(api.push_to_talk())
        api._agent_lock.release()
        return {"success": True}

    api.ask_mistai = ask
    api.push_to_talk()
    assert [r.get("error") for r in seen] == ["listening", "busy"]
    assert not any(r.get("stopped") for r in seen)


def test_other_listens_never_use_the_proxy(monkeypatch):
    # The shared path still runs its 0.3s adjustment (a few quiet chunks) first.
    api = _second_press_api(monkeypatch, [_Stream("qqqqqqqLLLLLLLLLL")], heard=["yes"])
    api.recognizer = api.ptt_recognizer               # a working shared stub
    api._ptt_stop.set()                               # even with a stop pending
    assert api._listen_once(timeout=5) == "yes"       # e.g. a voice ask_user answer
    assert not isinstance(api.microphone.listened_on[0], _StoppableStream)


# ============================================================
# LISTEN SETTINGS
# ============================================================

# Push-to-talk listening settings (Api._listen_once(ptt=True)).
#
# A press listens on its OWN recognizer: 2.0s pause, 30s phrase limit, and no
# noise adjustment (stt.PressRecognizer). Every other listen (wake conversation, voice
# ask_user, confirmations) keeps the shared recognizer exactly as before.
# [VoiceTiming] gains mic_open (mic_acquired -> mic_open: opening the mic;
# mic_open -> listen_start: until the mic delivers sound). Stubbed mic and recognizers only.


# ============================================================
# LISTEN SETTINGS HELPERS
# ============================================================

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ============================================================
# LISTEN SETTINGS CLOCK
# ============================================================

class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


# ============================================================
# LISTEN SETTINGS MIC
# ============================================================

class _ListenSettingsMic:
    """Opening the mic takes `open_s` on the fake clock."""

    def __init__(self, clock, open_s=0.0):
        self.clock, self.open_s = clock, open_s

    def __enter__(self):
        self.clock.t += self.open_s
        return self

    def __exit__(self, *a):
        return False


# ============================================================
# LISTEN SETTINGS REC
# ============================================================

class _ListenSettingsRec:
    pause_threshold, non_speaking_duration = 0.8, 0.5     # sr.Recognizer defaults

    def __init__(self, clock, name, calls, adjust_raises=None):
        self.clock, self.name, self.calls = clock, name, calls
        self.adjust_raises = adjust_raises

    def adjust_for_ambient_noise(self, src, duration=1):
        self.calls.append((self.name, "adjust", duration))
        if self.adjust_raises:
            raise self.adjust_raises
        self.clock.t += duration

    def listen(self, src, timeout=None, phrase_time_limit=None):
        self.calls.append((self.name, "listen", timeout, phrase_time_limit,
                           self.pause_threshold, self.non_speaking_duration))
        return object()

    def recognize_google(self, audio):
        return "open my banking password"


# ============================================================
# LISTEN SETTINGS HELPERS (2)
# ============================================================

@pytest.fixture
def setup(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(api_mod.time, "monotonic", clock)
    lines, calls = [], []
    api = Api.__new__(Api)
    api._mic_lock = threading.Lock()
    api._listen_waiting = threading.Event()
    api.microphone = _ListenSettingsMic(clock, open_s=0.25)
    api.voice_timer = VoiceTimer(clock=clock, log=lines.append)
    api.recognizer = _ListenSettingsRec(clock, "shared", calls)
    api.ptt_recognizer = _ListenSettingsRec(clock, "ptt", calls)
    return api, clock, lines, calls


def _listen_settings_press(api, timeout=6):
    api.voice_timer.start("ptt")
    return api._listen_once(timeout=timeout, ptt=True)


def _marks(lines):
    return [re.match(r"\[VoiceTiming\] \w+: (\S+) \+(\d+\.\d+)s", l).groups() for l in lines
            if l.startswith("[VoiceTiming]")]


# -- push-to-talk's own settings ----------------------------------------------------------


# ============================================================
# LISTEN SETTINGS TESTS
# ============================================================

def test_a_press_uses_its_own_recognizer_and_settings(setup, capsys):
    api, _clock, lines, calls = setup
    assert _listen_settings_press(api) == "open my banking password"
    # No noise adjustment first: it would throw away what is said meanwhile.
    assert calls == [("ptt", "listen", 6, 30, 2.0, 0.5)]   # timeout, limit, pause, non-speaking
    shared = api.recognizer                                  # never touched
    assert (shared.pause_threshold, shared.non_speaking_duration) == (0.8, 0.5)
    assert (config.PTT_PAUSE_THRESHOLD, config.PTT_PHRASE_TIME_LIMIT,
            config.PTT_THRESHOLD_MAX_AGE) == (2.0, 30, 600)
    out = capsys.readouterr().out + "\n".join(lines)
    # The heard words never reach a log ("open" is also in the mark mic_open).
    assert not any(w in out for w in VOICE_TIMING_SECRET_WORDS if w != "open")
    assert "open my" not in out


def test_mic_open_splits_opening_from_listening(setup):
    api, _clock, lines, _calls = setup
    _listen_settings_press(api)
    assert _marks(lines) == [("mic_acquired", "0.00"),
                             ("mic_open", "0.25"),          # opening the mic
                             ("listen_start", "0.00"),
                             ("speech_end", "0.00"), ("stt_done", "0.00")]


def test_the_recognizer_is_created_once_and_is_not_the_shared_one():
    api = Api.__new__(Api)
    api.recognizer = sr.Recognizer()
    first = api._ptt_recognizer()
    assert isinstance(first, sr.Recognizer) and first is not api.recognizer
    assert api._ptt_recognizer() is first


# -- the shared path still measures the noise ---------------------------------------------

def test_the_shared_path_never_reuses_or_shares_the_threshold(setup):
    api, _clock, _lines, calls = setup
    _listen_settings_press(api)
    api._listen_once(timeout=5)                              # e.g. a wake follow-up
    api._listen_once(timeout=5)
    assert [c[:2] for c in calls if c[0] == "shared"] == [
        ("shared", "adjust"), ("shared", "listen"), ("shared", "adjust"), ("shared", "listen")]


# -- every other listen is unchanged ---------------------------------------------------------

def test_the_shared_listen_keeps_its_defaults(setup):
    api, _clock, lines, calls = setup
    api.voice_timer.start("followup")
    api._listen_once(timeout=5)
    assert calls == [("shared", "adjust", 0.3), ("shared", "listen", 5, 15, 1.0, 0.5)]
    # Its [VoiceTiming] marks are unchanged too (no mic_open).
    assert [m[0] for m in _marks(lines)] == ["mic_acquired", "listen_start", "speech_end",
                                            "stt_done"]


def test_only_push_to_talk_passes_ptt():
    """Voice ask_user and confirmations call _listen_once without ptt; only
    push-to-talk's two listens pass it (a command; words for a running task)."""
    found = []
    for rel in ("core/api.py", "core/agent.py", "core/planner.py"):
        with open(os.path.join(REPO, rel), encoding="utf-8") as f:
            for line in f:
                if re.search(r"\b(?:self|api)\._listen_once\(", line):
                    found.append((rel, "ptt=True" in line))
    ptt = [rel for rel, on in found if on]
    assert ptt == ["core/api.py"] * 2
    # The other callers, all default: voice ask_user and Api.ask_confirmation
    # (the agent's and the planner's confirmations).
    assert len(found) - len(ptt) >= 2


# ============================================================
# VOICE DIAGNOSTICS
# ============================================================

# MISTAI_VOICE_DIAG=1: one "[VoiceDiag]" line per _listen_once, numbers and
# an exception type only. Off by default. Recognition settings are unchanged.


# ============================================================
# VOICE DIAGNOSTICS HELPERS
# ============================================================

SPOKEN = "yes send it to joanne quillfeather"
LINE_RX = re.compile(
    r"^\[VoiceDiag\] (\w+) listen: clip=(na|\d+\.\d\d)s rms=(na|\d+) peak=(na|\d+) "
    r"sr=(na|\d+) thr=(na|\d+)->(na|\d+) since_tts=(na|\d+\.\d\d)s "
    r"mic_wait=(na|\d+\.\d\d)s rec=(shared|ptt) result=(\w+)$")


# ============================================================
# VOICE DIAGNOSTICS MIC
# ============================================================

class _VoiceDiagnosticsMic:
    SAMPLE_RATE = 16000
    SAMPLE_WIDTH = 2
    stream = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ============================================================
# VOICE DIAGNOSTICS HELPERS (2)
# ============================================================

def _voice_diagnostics_audio(level=1000, seconds=0.5, rate=16000):
    n = int(seconds * rate)
    return sr.AudioData(struct.pack(f"<{n}h", *([level, -level] * (n // 2))), rate, 2)


# ============================================================
# VOICE DIAGNOSTICS API
# ============================================================

def _voice_diagnostics_api(monkeypatch, outcome, *, finished_ago=0.4, speaking=False, ptt=False):
    """A bare Api whose listen returns 0.5 s of a square wave at 1000 and whose
    recognizer then returns SPOKEN or raises ``outcome``."""
    api = Api.__new__(Api)
    api._mic_lock = threading.Lock()
    api._listen_waiting = threading.Event()
    api.microphone = _VoiceDiagnosticsMic()
    api.voice_timer = VoiceTimer(log=lambda _l: None)
    now = 1000.0
    monkeypatch.setattr("core.api.time.monotonic", lambda: now)
    api.tts = SimpleNamespace(speaking=speaking,
                              finished_at=None if finished_ago is None else now - finished_ago)
    calls = []

    class Rec:
        energy_threshold = 300

        def adjust_for_ambient_noise(self, src, duration=1):
            calls.append(("adjust", duration))
            self.energy_threshold = 845

        def listen(self, src, timeout=None, phrase_time_limit=None):
            calls.append(("listen", timeout, phrase_time_limit))
            if outcome is sr.WaitTimeoutError:
                raise sr.WaitTimeoutError("listening timed out while waiting for phrase")
            return _voice_diagnostics_audio()

        def recognize_google(self, audio):
            calls.append(("recognize",))
            if isinstance(outcome, type) and issubclass(outcome, Exception):
                raise outcome()
            return SPOKEN

    api.recognizer = Rec()
    api.ptt_recognizer = Rec()
    api._ptt_calibrated_at = None
    api.calls = calls
    return api


# ============================================================
# VOICE DIAGNOSTICS HELPERS (3)
# ============================================================

@pytest.fixture
def diag_on(monkeypatch):
    monkeypatch.setenv("MISTAI_VOICE_DIAG", "1")


def _lines(out):
    return [l for l in out.splitlines() if l.startswith("[VoiceDiag]")]


# ============================================================
# VOICE DIAGNOSTICS TESTS
# ============================================================

@pytest.mark.parametrize("outcome, result", [
    (None, "ok"), (sr.UnknownValueError, "UnknownValueError"),
    (sr.RequestError, "RequestError"), (sr.WaitTimeoutError, "WaitTimeoutError"),
])
def test_one_line_per_listen_with_numbers_and_the_exception_type(monkeypatch, capsys, diag_on,
                                                                 outcome, result):
    api = _voice_diagnostics_api(monkeypatch, outcome)
    api.voice_timer.start("confirm")
    Api._listen_once(api, timeout=10)
    lines = _lines(capsys.readouterr().out)
    assert len(lines) == 1
    m = LINE_RX.match(lines[0])
    assert m, lines[0]
    label, clip, rms, peak, rate, thr0, thr1, since, wait, rec, res = m.groups()
    assert (label, rec, res, thr0, thr1, since, rate) == (
        "confirm", "shared", result, "300", "845", "0.40", "16000")
    if outcome is sr.WaitTimeoutError:
        assert (clip, rms, peak) == ("na", "na", "na")   # no audio was captured
    else:
        assert (clip, rms, peak) == ("0.50", "1000", "1000")


def test_the_line_never_carries_the_transcript(monkeypatch, capsys, diag_on):
    api = _voice_diagnostics_api(monkeypatch, None)
    assert Api._listen_once(api, timeout=10) == SPOKEN
    out = capsys.readouterr().out
    tokens = set(re.findall(r"[a-z]+", _lines(out)[0].split("listen:", 1)[1]))
    assert tokens <= {"clip", "s", "rms", "peak", "sr", "thr", "since", "tts", "mic", "wait",
                      "rec", "shared", "result", "ok"}
    assert "quillfeather" not in out.lower() and "joanne" not in out.lower()


def test_label_falls_back_to_listen_and_since_tts_is_na_while_speaking(monkeypatch, capsys,
                                                                       diag_on):
    api = _voice_diagnostics_api(monkeypatch, sr.UnknownValueError, speaking=True)
    Api._listen_once(api, timeout=10)
    line = _lines(capsys.readouterr().out)[0]
    assert line.startswith("[VoiceDiag] listen listen:") and "since_tts=nas" in line


def test_push_to_talk_reports_its_own_recognizer_and_settings_are_unchanged(monkeypatch,
                                                                             capsys, diag_on):
    api = _voice_diagnostics_api(monkeypatch, None)
    api._voice_mark = lambda *a, **k: None
    Api._listen_once(api, timeout=5, ptt=True)
    assert "rec=ptt" in _lines(capsys.readouterr().out)[0]
    from core.config import PTT_PAUSE_THRESHOLD, PTT_PHRASE_TIME_LIMIT
    assert api.ptt_recognizer.pause_threshold == PTT_PAUSE_THRESHOLD
    assert ("listen", 5, PTT_PHRASE_TIME_LIMIT) in api.calls


@pytest.mark.parametrize("diag", [None, "1"])
def test_the_shared_listen_settings_are_the_same_with_and_without_diag(monkeypatch, capsys,
                                                                       diag):
    if diag:
        monkeypatch.setenv("MISTAI_VOICE_DIAG", diag)
    else:
        monkeypatch.delenv("MISTAI_VOICE_DIAG", raising=False)
    api = _voice_diagnostics_api(monkeypatch, None)
    Api._listen_once(api, timeout=10)
    assert api.calls == [("adjust", 0.3), ("listen", 10, 15), ("recognize",)]
    assert (api.recognizer.pause_threshold, api.recognizer.non_speaking_duration) == (1.0, 0.5)
    assert bool(_lines(capsys.readouterr().out)) is bool(diag)


def test_off_by_default(monkeypatch, capsys):
    monkeypatch.delenv("MISTAI_VOICE_DIAG", raising=False)
    from core.config import voice_diag_enabled
    assert voice_diag_enabled() is False
    Api._listen_once(_voice_diagnostics_api(monkeypatch, sr.UnknownValueError), timeout=10)
    assert _lines(capsys.readouterr().out) == []


def test_a_broken_stat_never_breaks_the_listen(monkeypatch, capsys, diag_on):
    api = _voice_diagnostics_api(monkeypatch, None)
    api.microphone.SAMPLE_RATE = "weird"
    api.recognizer.energy_threshold = None
    api.recognizer.adjust_for_ambient_noise = lambda src, duration=1: None
    assert Api._listen_once(api, timeout=10) == SPOKEN
    assert "thr=na->na" in _lines(capsys.readouterr().out)[0]


def test_tts_records_when_the_last_utterance_finished():
    from queue import Queue

    from core import tts as tts_mod
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._q, t._cv, t._outstanding, t.finished_at = Queue(), threading.Condition(), 2, None
    t._speak_one = lambda gen, text: None
    threading.Thread(target=t._worker, daemon=True).start()
    t._q.put((0, "first"))
    t._q.join()
    assert t.finished_at is None and t.speaking          # one still outstanding
    t._q.put((0, "second"))
    t._q.join()
    assert t.finished_at is not None and not t.speaking


# ============================================================
# VOICE TURNS
# ============================================================

# Voice turns in the chat (Api._voice_ask, ui/html.py handleVoiceTurn /
# handleVoiceReply): push-to-talk and the wake conversation both show what Mist
# HEARD and the result, like a typed turn. The words reach the page only,
# escaped, and are never logged. Stubbed mic and recognizer; Node tests skip
# when Node is missing.
#
# Merged by area (pure moves, no test changed) from: test_voice_turns.py, test_task_ack_heartbeat.py.


# ============================================================
# VOICE TURNS HELPERS
# ============================================================

# A quote, an apostrophe and a script tag, in both the words and the reply.
HEARD = 'open "notes" it\'s </script><script>alert(1)</script> banking password'


REPLY = 'Opened "notes" </script><b>bold</b> it\'s done'


VOICE_TURNS_SECRET_WORDS = ("notes", "banking", "password", "alert", "script")


def _ok(speech=REPLY, steps=2):
    return {"success": True, "command": {"action": "done", "parameter": "", "speech": speech},
            "steps": steps, "error": ""}


# ============================================================
# VOICE TURNS VOICE API
# ============================================================

def _voice_api(result=None):
    api = Api.__new__(Api)
    api.events = []
    api._notify_js = api.events.append

    def ask(message, model=None, gender=None, input_mode="text"):
        api.events.append(("ask_mistai", message, gender, input_mode))
        if isinstance(result, Exception):
            raise result
        return result if result is not None else _ok()

    api.ask_mistai = ask
    return api


# ============================================================
# VOICE TURNS HELPERS (2)
# ============================================================

def _turn(words):
    return f'handleVoiceTurn("{esc(words)}")'


def _reply(success, speech, steps, error):
    return (f'handleVoiceReply({"true" if success else "false"},"{esc(speech)}",'
            f'{steps},"{esc(error)}")')


# -- _voice_ask ---------------------------------------------------------------------


# ============================================================
# VOICE TURNS TESTS
# ============================================================

@pytest.mark.parametrize("result, reply", [
    (_ok(), (True, REPLY, 2, "")),
    ({"success": False, "command": {"speech": "I'm still working on 'x'. Say stop, or wait."},
      "steps": 0, "error": "busy", "busy": True},
     (False, "I'm still working on 'x'. Say stop, or wait.", 0, "busy")),
    ({"success": False, "command": {"speech": ""}, "steps": 0, "error": "still_running"},
     (False, "", 0, "still_running")),
    ({"success": False, "error": "boom"}, (False, "", 0, "boom")),
])
def test_voice_ask_sends_the_words_then_the_result(result, reply):
    api = _voice_api(result)
    assert api._voice_ask(HEARD, "female") is result
    assert api.events == [_turn(HEARD), ("ask_mistai", HEARD, "female", "voice"),
                          _reply(*reply)]


def test_a_failed_turn_still_closes_the_chat_turn():
    api = _voice_api(RuntimeError(HEARD))
    with pytest.raises(RuntimeError):
        api._voice_ask(HEARD, "none")
    assert api.events[-1] == _reply(False, "", 0, "Voice turn failed")


def test_words_and_reply_are_escaped_for_the_js_string():
    api = _voice_api()
    api._voice_ask(HEARD, "none")
    turn, reply = api.events[0], api.events[-1]
    for js in (turn, reply):
        body = js.split("(", 1)[1].rsplit(")", 1)[0]
        # Every quote inside a string argument is escaped, so the call has
        # exactly its own delimiters and nothing can end the string early.
        unescaped = [i for i, c in enumerate(body) if c in "\"'" and body[i - 1] != "\\"]
        assert len(unescaped) == (2 if js is turn else 4)
    assert '\\"notes\\"' in turn and "it\\'s" in turn


# -- both voice paths go through it ---------------------------------------------------

def test_push_to_talk_shows_the_turn(monkeypatch, capsys):
    api = _ptt_api(monkeypatch, heard=HEARD)
    api.voice_timer = VoiceTimer()
    api.ask_mistai = lambda message, gender=None, input_mode="text", model=None: (
        api.events.append(("ask_mistai", message, input_mode)), _ok())[1]
    api.push_to_talk()
    turns = [e for e in api.events if isinstance(e, str) and e.startswith("handleVoice")]
    assert turns == [_turn(HEARD), _reply(True, REPLY, 2, "")]
    assert api.events.index(turns[0]) < api.events.index(("ask_mistai", HEARD, "voice")) \
        < api.events.index(turns[1])
    out = capsys.readouterr().out
    assert "[VoiceTiming] ptt:" in out                   # the turn was logged...
    assert not any(w in out for w in VOICE_TURNS_SECRET_WORDS)       # ...but never its words


# -- the page -----------------------------------------------------------------------

def test_page_handlers_use_text_only_and_steps_open_the_task_block():
    js = _script()
    turn = js.split("function handleVoiceTurn(text){", 1)[1].split("\n}\n", 1)[0]
    reply = js.split("function handleVoiceReply(success,speech,steps,error){", 1)[1] \
        .split("\n}\n", 1)[0]
    assert "stepEl" not in js and "step-progress" not in HTML     # the old step card is gone
    assert "addMsg(String(text||''),'user').classList.add('voice');" in turn
    assert "showResult(" in reply
    assert "innerHTML" not in turn + reply
    # Every function that puts task text into the chat writes textContent only.
    for name in ("function newTurn(){", "function handleAgentStep(n,action,param,speech,label){",
                 "function finishTurn(t,res){", "function showResult(res) {",
                 "function handleGreeting(speech,recap){"):
        body = js.split(name, 1)[1].split("\n}\n", 1)[0]
        assert "innerHTML" not in body, name
    # One display path for typed and voice turns.
    assert js.count("function showResult(res)") == 1 and "showResult(res);" in js
    assert ".msg.user.voice::before{content:'\U0001F3A4';" in HTML


def test_page_has_no_control_characters():
    """The page is a normal (non-raw) Python string: a stray backslash
    escape such as \\1 or \\0 turns into a control character."""
    assert [hex(ord(c)) for c in HTML if ord(c) < 32 and c not in "\n\r\t"] == []


# ============================================================
# VOICE TURNS HELPERS (3)
# ============================================================

def _python_notifications(words, result, steps_between=()):
    api = _voice_api(result)
    api._voice_ask(words, "none")
    turn, reply = api.events[0], api.events[-1]
    return [{"js": turn}] + [{"js": s} for s in steps_between] + [{"js": reply}]


# As Api.ask_mistai's _on_step sends them: the action, no parameter or
# speech, and the friendly label (floating_orb.chat_step_label).
STEPS = ['handleAgentStep(1,"open_app","","","Opening an app")',
         'handleAgentStep(2,"type_text","","","Typing")']
TURN = "msg assistant turn"


# ============================================================
# VOICE TURNS TESTS (3)
# ============================================================

@needs_node
def test_one_voice_turn_on_the_page(tmp_path):
    actions = _python_notifications(HEARD, _ok(), STEPS)
    r = _run_page(tmp_path, actions=actions)
    # While it runs: one block with the live status line (label + step number).
    assert r["actions"][2]["chat"] == [["msg user", HEARD, True],
                                       [TURN, "Typing · step 2", False]]
    chat = r["actions"][-1]["chat"]
    assert chat == [
        ["msg user", HEARD, True],                  # exactly what was heard, with the mic
        [TURN, "2 steps | " + REPLY, False],        # ONE block: steps chip, then the answer
    ]
    assert r["actions"][-1]["errors"] == []


@needs_node
def test_two_voice_tasks_in_a_row_get_separate_blocks(tmp_path):
    actions = (_python_notifications("open notepad", _ok("Done.", 1), STEPS[:1])
               + _python_notifications("open calculator", _ok("Done too.", 2), STEPS))
    chat = _run_page(tmp_path, actions=actions)["actions"][-1]["chat"]
    assert chat == [["msg user", "open notepad", True], [TURN, "1 step | Done.", False],
                    ["msg user", "open calculator", True], [TURN, "2 steps | Done too.", False]]


# ============================================================
# ONE BLOCK PER TASK (the conversation panel)
# ============================================================
# A task's steps, live status and answer are one Mist message: no step card,
# no done card, no separate "Completed in N steps" line; the steps chip opens
# the step list; a question shows once, in its own bubble.

_CHIP = ("chat.children[chat.children.length-1].children"
         ".find(c => c.className === 'turn-chip').onclick();")


@needs_node
def test_the_steps_chip_opens_the_step_list_with_repeats_folded(tmp_path):
    steps = STEPS + ['handleAgentStep(3,"type_text","","","Typing")',
                     'handleAgentStep(4,"done","","","")']       # never sent; ignored anyway
    actions = _python_notifications("x", _ok("All set.", 4), steps) + [{"js": _CHIP}, {"js": _CHIP}]
    r = _run_page(tmp_path, actions=actions)
    shut, opened, closed = (r["actions"][i]["chat"][-1] for i in (-3, -2, -1))
    assert shut == [TURN, "4 steps | All set.", False]
    assert opened == [TURN, "4 steps | Opening an app | Typing ×2 | All set.", False]
    assert closed == shut
    assert "Completed in" not in json.dumps(r) and "done" not in opened[1]


@needs_node
def test_a_question_shows_once_and_the_block_stays_last(tmp_path):
    actions = [{"js": 'handleVoiceTurn("find my file")'},
               {"js": STEPS[0]},
               {"js": 'handleAgentStep(2,"ask_user","","","Asked you")'},
               {"js": 'showAskUserPrompt("Which folder?")'},
               {"js": 'handleAgentStep(3,"find_file","","","Working with files")'},
               {"js": 'handleVoiceReply(true,"Found it.",3,"")'}]
    r = _run_page(tmp_path, actions=actions)
    asked = r["actions"][3]["chat"]
    assert [c[0] for c in asked] == ["msg user", TURN, "msg assistant"]
    assert asked[1][1] == "Asked you · step 2"          # the label, never the question
    running = r["actions"][4]["chat"]
    assert [c[0] for c in running] == ["msg user", "msg assistant", TURN]   # moved below it
    chat = r["actions"][-1]["chat"]
    assert chat == [["msg user", "find my file", True],
                    ["msg assistant", "Which folder?", False],
                    [TURN, "3 steps | Found it.", False]]
    assert json.dumps(chat).count("Which folder?") == 1


@needs_node
def test_a_chat_reply_is_a_block_with_no_chip_and_old_four_argument_steps_still_work(tmp_path):
    actions = (_python_notifications("hi", _ok("Hello!", 0))
               + [{"js": 'handleVoiceTurn("open it")'},
                  {"js": 'handleAgentStep(1,"open_app","notepad","")'}])   # old 4-arg form
    chat = _run_page(tmp_path, actions=actions)["actions"][-1]["chat"]
    assert chat[1] == [TURN, "Hello!", False]
    assert chat[-1] == [TURN, "Working · step 1", False]    # no parameter shown, ever
    assert "notepad" not in json.dumps(chat)


@needs_node
def test_a_failed_task_ends_its_block_and_a_background_task_closes_when_idle(tmp_path):
    failed = {"success": False, "command": {"speech": "Stopped."}, "steps": 2, "error": "stopped by user"}
    running = {"success": False, "command": {"speech": ""}, "steps": 0, "error": "still_running"}
    actions = (_python_notifications("a", failed, STEPS)
               + _python_notifications("b", running, STEPS[:1])
               + [{"js": "syncBusy();"}])
    r = _run_page(tmp_path, actions=actions)
    before = r["actions"][-2]["chat"]
    assert before[1] == [TURN, "2 steps | Stopped.", False]
    assert before[3] == [TURN, "Opening an app · step 1", False]       # still running
    assert before[4][0] == "msg system"
    after = r["actions"][-1]["chat"]
    assert after[-1] == [TURN, "1 step", False]         # closed once Python says idle, below the note
    assert r["actions"][-1]["errors"] == []


@needs_node
def test_welcome_home_greeting_and_recap_are_one_block(tmp_path):
    actions = [{"js": 'handleGreeting("Welcome home.","Last time: Mist.")'},
               {"js": 'handleVoiceTurn("i\'m home")'},
               {"js": 'handleGreeting("","Last time: Mist.")'},
               {"js": 'handleVoiceReply(true,"Welcome home.",0,"")'}]
    chat = _run_page(tmp_path, actions=actions)["actions"][-1]["chat"]
    assert chat == [[TURN, "Welcome home. | Last time: Mist.", False],
                    ["msg user", "i'm home", True],
                    [TURN, "Welcome home. | Last time: Mist.", False]]


def test_python_sends_the_step_label_and_never_the_done_step_or_a_parameter():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "core", "api.py"), encoding="utf-8").read()
    body = src.split("def _on_step(n, action, param, speech):", 1)[1].split("def _on_done", 1)[0]
    assert 'if action == "done":' in body                       # the answer ends the turn
    assert "handleAgentStep({n},\"{esc(action)}\",\"\",\"\",\"{esc(chat_step_label(self, action))}\")" in body
    assert "esc(str(param))" not in body and "esc(speech)" not in body


@needs_node
def test_busy_and_still_running_voice_replies_look_like_typed_ones(tmp_path):
    busy = {"success": False, "command": {"speech": "I'm still working on 'x'."},
            "steps": 0, "error": "busy"}
    running = {"success": False, "command": {"speech": ""}, "steps": 0,
               "error": "still_running"}
    actions = _python_notifications("a", busy) + _python_notifications("b", running)
    chat = _run_page(tmp_path, actions=actions)["actions"][-1]["chat"]
    assert chat[1] == ["msg system", "I'm still working on 'x'.", False]
    assert chat[3][0] == "msg system" and chat[3][1].startswith("Still working on this")


# -- a failed result that has speech shows the speech, once -------------------------


# ============================================================
# VOICE TURNS HELPERS (4)
# ============================================================

NO_ANSWER = {"success": False, "command": {"action": "done", "parameter": "",
                                           "speech": "I couldn't read the answer."},
             "steps": 3, "error": "no answer"}


NO_SPEECH = {"success": False, "command": {"speech": ""}, "steps": 0, "error": "boom"}


# ============================================================
# API ERROR RESULT
# ============================================================

def _api_error_result():
    """What ask_mistai returns for a failed LLM call: the agent sets error and
    speech to the same describe_api_error() sentence."""
    from core.config import describe_api_error
    response = SimpleNamespace(status_code=503, json=lambda: {"error": "overloaded"})
    message = describe_api_error(response)
    return message, {"success": False, "command": {"action": "done", "parameter": "",
                                                   "speech": message},
                     "steps": 0, "error": message}


# ============================================================
# VOICE TURNS TESTS (4)
# ============================================================

def test_show_result_prefers_speech_after_busy_and_still_running():
    js = _script()
    body = js.split("function showResult(res) {", 1)[1].split("\n}\n", 1)[0]
    order = [body.index(s) for s in ("res.error === 'busy'", "res.error === 'still_running'",
                                     "} else if (speech.trim()) {",
                                     "addMsg('Error: ' + (res.error || 'Unknown'), 'error');")]
    assert order == sorted(order)
    # A failure Mist explained is the answer of the task's block (failed look).
    assert "finishTurn(t || newTurn(), {steps: res.steps, answer: speech, failed: true});" in body
    assert "innerHTML" not in body          # every path writes textContent only


# ============================================================
# VOICE TURNS HELPERS (5)
# ============================================================

def _typed(results):
    """Typed turns through the page's real send() and showResult()."""
    actions = [{"js": "inp.value='question " + str(i) + "';send();"} for i in range(len(results))]
    return actions, {"ask": results}


# ============================================================
# VOICE TURNS TESTS (5)
# ============================================================

@needs_node
def test_typed_no_answer_shows_the_honest_line_and_no_speech_shows_the_error(tmp_path):
    actions, cfg = _typed([NO_ANSWER, NO_SPEECH])
    r = _run_page(tmp_path, actions=actions, **cfg)
    chat = r["actions"][-1]["chat"]
    assert [c[:2] for c in chat] == [
        ["msg user", "question 0"],
        ["msg assistant turn", "3 steps | I couldn't read the answer."],
        ["msg user", "question 1"],
        ["msg error", "Error: boom"],
    ]
    assert r["actions"][-1]["errors"] == []


@needs_node
def test_an_api_error_is_shown_once_typed_and_voice(tmp_path):
    message, result = _api_error_result()
    actions, cfg = _typed([result])
    actions += _python_notifications("a voice question", result)
    chat = _run_page(tmp_path, actions=actions, **cfg)["actions"][-1]["chat"]
    texts = [c[1] for c in chat]
    assert texts.count(message) == 2                       # once per turn
    assert not any(t.startswith("Error:") for t in texts)
    assert [c[0] for c in chat if c[1] == message] == ["msg assistant turn", "msg assistant turn"]


@needs_node
def test_voice_no_answer_shows_the_honest_line_and_no_speech_shows_the_error(tmp_path):
    actions = (_python_notifications("what does it say", NO_ANSWER)
               + _python_notifications("and now", NO_SPEECH))
    chat = _run_page(tmp_path, actions=actions)["actions"][-1]["chat"]
    assert chat == [
        ["msg user", "what does it say", True],
        ["msg assistant turn", "3 steps | I couldn't read the answer.", False],
        ["msg user", "and now", True],
        ["msg error", "Error: boom", False],
    ]


# ==========================================================================
# moved from tests/test_task_ack_heartbeat.py
# Voice tasks: a fixed spoken "On it." when the agent starts, and a fixed
# "Still working." heartbeat while a long run goes on (core/api.py).
# ==========================================================================


# ============================================================
# VOICE TURNS HELPERS (6)
# ============================================================

TASK = '{"route": "task", "reply": ""}'


# ============================================================
# VOICE TURNS FAKE TIMER
# ============================================================

class FakeTimer:
    def __init__(self, delay, fn, args=()):
        self.delay, self.fn, self.args = delay, fn, args
        self.daemon = False
        self.started = self.cancelled = False
        FakeTimer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.fn(*self.args)


# ============================================================
# VOICE TURNS HELPERS (7)
# ============================================================

@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    FakeTimer.made = []
    monkeypatch.setattr(api_mod.threading, "Timer", FakeTimer)
    monkeypatch.setattr(api_mod.time, "monotonic", lambda: now[0])
    monkeypatch.delenv("MISTAI_TASK_ACK", raising=False)
    monkeypatch.delenv("MISTAI_NARRATION", raising=False)
    return now


def _voice_task(monkeypatch, message="open notepad", mode="voice", reply=TASK, level="full",
                **kw):
    # Full = the ack and heartbeat as they always were (speech level, tts NARRATION BUDGET).
    api = _routing_api(monkeypatch, reply, **kw)
    api.speech_level = lambda: level
    result = Api.ask_mistai(api, message, input_mode=mode)
    return api, result


def _fire_last(clock, at):
    clock[0] = at
    FakeTimer.made[-1].fire()


# -- config -------------------------------------------------------------------------


# ============================================================
# VOICE TURNS TESTS (6)
# ============================================================

def test_task_ack_setting_defaults_on_and_is_read_at_call_time(monkeypatch):
    monkeypatch.delenv("MISTAI_TASK_ACK", raising=False)
    assert config.task_ack_enabled() is True
    monkeypatch.setenv("MISTAI_TASK_ACK", "0")
    assert config.task_ack_enabled() is False
    monkeypatch.setenv("MISTAI_TASK_ACK", "maybe")          # env_flag: default
    assert config.task_ack_enabled() is True


@pytest.mark.parametrize("value, mode", [
    (None, "milestones"), ("off", "off"), (" OFF ", "off"), ("milestones", "milestones"),
    ("verbose", "milestones"), ("", "milestones"),
])
def test_narration_mode(monkeypatch, value, mode):
    if value is None:
        monkeypatch.delenv("MISTAI_NARRATION", raising=False)
    else:
        monkeypatch.setenv("MISTAI_NARRATION", value)
    assert config.narration_mode() == mode


# -- "On it." -------------------------------------------------------------------


def test_a_voice_task_hears_on_it_exactly_once_before_the_minimize(monkeypatch, clock):
    api = _routing_api(monkeypatch, TASK)
    api.speech_level = lambda: "full"
    order = []
    api.speak = lambda text: order.append(("speak", text))     # no keyword arguments
    api.minimize_window = lambda: order.append(("minimize",))
    Api.ask_mistai(api, "open notepad", input_mode="voice")
    assert order == [("speak", "On it."), ("minimize",)]
    _finish(api)


@pytest.mark.parametrize("message, mode, reply, kw, spoken", [
    ("tell me a joke", "voice", CHAT, {}, ["Ha."]),                      # chat
    ("thanks", "voice", CHAT, {}, ["You're welcome."]),                  # filler
    ("open notepad", "text", TASK, {}, []),                              # typed
    ("resume Site", "voice", TASK, {"resumable": SimpleNamespace(name="Site")}, []),
])
def test_no_ack_for_chat_filler_typed_or_resume(monkeypatch, clock, message, mode, reply, kw,
                                                spoken):
    api, _ = _voice_task(monkeypatch, message, mode, reply, **kw)
    assert api.rec["spoken"] == spoken
    _finish(api)


def test_no_ack_for_a_busy_turn(monkeypatch, clock):
    api = _routing_api(monkeypatch, TASK)
    api._agent_lock.acquire()
    api._agent_task = "open calculator"
    result = Api.ask_mistai(api, "open notepad", input_mode="voice")
    assert result["error"] == "busy"
    assert "On it." not in api.rec["spoken"] and len(api.rec["spoken"]) == 1
    assert FakeTimer.made == []


def test_no_ack_with_the_setting_off(monkeypatch, clock):
    monkeypatch.setenv("MISTAI_TASK_ACK", "0")
    api, _ = _voice_task(monkeypatch)
    assert api.rec["spoken"] == []
    _finish(api)


# -- heartbeat ------------------------------------------------------------------------


def test_heartbeat_fires_at_20s_at_most_twice(monkeypatch, clock):
    api, _ = _voice_task(monkeypatch)
    assert api.rec["spoken"] == ["On it."]
    assert len(FakeTimer.made) == 1
    timer = FakeTimer.made[0]
    assert timer.started and timer.daemon and timer.delay == api_mod.HEARTBEAT_SECONDS
    _fire_last(clock, 1020.0)
    assert api.rec["spoken"] == ["On it.", "Still working."]
    assert FakeTimer.made[-1].delay == 20
    _fire_last(clock, 1040.0)
    assert api.rec["spoken"] == ["On it.", "Still working.", "Still working."]
    assert len(FakeTimer.made) == 2                       # no third timer
    _finish(api)


def test_heartbeat_counts_from_the_last_thing_mist_said(monkeypatch, clock):
    api, _ = _voice_task(monkeypatch)
    api._last_spoke_at = 1012.0                          # e.g. an ask_user question
    _fire_last(clock, 1020.0)
    assert api.rec["spoken"] == ["On it."]
    assert FakeTimer.made[-1].delay == pytest.approx(12.0)
    _fire_last(clock, 1032.0)
    assert api.rec["spoken"][-1] == "Still working."
    _finish(api)


@pytest.mark.parametrize("busy", ["_listen_waiting", "_ptt_waiting", "_awaiting_text_answer",
                                  "tts"])
def test_never_while_listening_or_speaking(monkeypatch, clock, busy):
    api, _ = _voice_task(monkeypatch)
    if busy == "tts":
        api.tts = SimpleNamespace(speaking=True)
    else:
        setattr(api, busy, threading.Event())
        getattr(api, busy).set()
    _fire_last(clock, 1020.0)
    _fire_last(clock, 1100.0)
    assert api.rec["spoken"] == ["On it."]
    assert FakeTimer.made[-1].delay == api_mod.HEARTBEAT_POLL_SECONDS
    # Once Mist is quiet again, the 20 s count starts from there.
    if busy == "tts":
        api.tts.speaking = False
    else:
        getattr(api, busy).clear()
    _fire_last(clock, 1101.0)
    assert api.rec["spoken"] == ["On it."]
    _fire_last(clock, 1120.0)
    assert api.rec["spoken"] == ["On it.", "Still working."]
    _finish(api)


def test_never_after_a_stop_request(monkeypatch, clock):
    api, _ = _voice_task(monkeypatch)
    api._stop_requested.set()
    n = len(FakeTimer.made)
    _fire_last(clock, 1020.0)
    assert api.rec["spoken"] == ["On it."]
    assert len(FakeTimer.made) == n                       # nothing rescheduled
    _finish(api)


@pytest.mark.parametrize("end", ["on_done", "on_error"])
def test_the_run_ending_cancels_the_heartbeat(monkeypatch, clock, end):
    api, _ = _voice_task(monkeypatch)
    timer = FakeTimer.made[-1]
    api.agent.callbacks[end]({"success": True} if end == "on_done" else "boom")
    assert timer.cancelled
    clock[0] = 1020.0
    timer.fn(*timer.args)          # a tick already under way when the cancel landed
    assert api.rec["spoken"] == ["On it."]
    assert len(FakeTimer.made) == 1


def test_an_error_before_the_agent_thread_starts_cancels_it(monkeypatch, clock):
    api = _routing_api(monkeypatch, TASK)
    api.speech_level = lambda: "full"

    def boom(*_a, **_k):
        raise RuntimeError("no agent")

    api.agent.run_project = boom
    result = Api.ask_mistai(api, "open notepad", input_mode="voice")
    assert result["success"] is False and not api._agent_lock.locked()
    assert FakeTimer.made[-1].cancelled


@pytest.mark.parametrize("mode, narration", [("text", None), ("voice", "off")])
def test_no_heartbeat_for_typed_tasks_or_with_narration_off(monkeypatch, clock, mode,
                                                            narration):
    if narration:
        monkeypatch.setenv("MISTAI_NARRATION", narration)
    api, _ = _voice_task(monkeypatch, mode=mode)
    assert FakeTimer.made == []
    _finish(api)


def test_the_heartbeat_log_carries_no_content(monkeypatch, clock, capsys):
    api, _ = _voice_task(monkeypatch, "message Joanne Quillfeather about the pier")
    _fire_last(clock, 1020.0)
    out = capsys.readouterr().out
    assert "[Heartbeat] 1/2" in out
    assert "Quillfeather" not in out and "pier" not in out
    _finish(api)


def test_the_real_timer_thread_never_outlives_the_task(monkeypatch):
    monkeypatch.delenv("MISTAI_NARRATION", raising=False)
    monkeypatch.setattr(api_mod, "HEARTBEAT_SECONDS", 0.05)
    api = _routing_api(monkeypatch, TASK)
    api.speech_level = lambda: "full"
    heard = threading.Event()
    spoken = []
    api.speak = lambda text: (spoken.append(text), text == "Still working." and heard.set())
    Api.ask_mistai(api, "open notepad", input_mode="voice")
    assert heard.wait(2)
    api.agent.callbacks["on_done"]({"success": True})

    def heartbeat_timers():
        return [t for t in threading.enumerate() if isinstance(t, threading.Timer)
                and getattr(t.function, "__func__", None) is Api._heartbeat_tick]

    for t in heartbeat_timers():
        t.join(1)
    assert heartbeat_timers() == []
    count = spoken.count("Still working.")
    threading.Event().wait(0.2)
    assert spoken.count("Still working.") == count <= api_mod.HEARTBEAT_MAX


# ============================================================
# AUDIO LEVELS
# ============================================================

# The orb's audio-reactive core reads two numbers: the open listen's mic level
# (core/api.py mic_level + _StoppableStream's on_level, reset when the listen
# ends) and the playing voice's level (core/tts.py rms_envelope +
# NeuralTTS.level, None for the pyttsx3 fallback); Api.audio_level() returns
# both. Numbers only: no audio is kept, nothing is logged.


# ============================================================
# AUDIO LEVELS HELPERS
# ============================================================

def _level_tts():
    from core import tts as tts_mod

    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._play, t._fallback_speaking = None, False
    return t


class _FakeSd:
    """sounddevice stand-in: records each owned stream's samples and, while
    the line plays (once _play is set), looks at the level, then ends it."""

    def __init__(self, engine, at):
        self.engine, self.at, self.played, self.seen = engine, at, [], []
        self.sd = _strict_sd(on_start=self._started)
        self.OutputStream, self.CallbackAbort = self.sd.OutputStream, self.sd.CallbackAbort

    def _started(self, stream):
        self.played.append((stream.data, stream.samplerate))

        def _pa_thread():
            deadline = time.monotonic() + 5
            while self.engine._play is None and time.monotonic() < deadline:
                time.sleep(0.001)
            started = self.engine._play[1]
            self.seen = [self.engine.level(now=started + t) for t in self.at]
            stream.finish()

        _REAL_THREAD(target=_pa_thread, daemon=True).start()


_REAL_THREAD = threading.Thread


# A strict sounddevice OutputStream stand-in: records calls, flags misuse
class _StrictStream:
    """Raises (and records in ``violations``) on a second close, on abort or
    close from a thread other than the one that opened it, and on any call
    after close. ``finish()`` plays PortAudio's thread ending the audio."""

    def __init__(self, owner_sd, samplerate=None, channels=None, dtype=None, callback=None,
                 finished_callback=None, **kw):
        self.sd, self.samplerate, self.channels, self.dtype = owner_sd, samplerate, channels, dtype
        self.callback, self.finished_callback, self.kw = callback, finished_callback, kw
        self.data = getattr(getattr(callback, "__self__", None), "data", None)
        self.owner = threading.get_ident()
        self.calls, self.closed, self._finished = [], False, False
        self._lock = threading.Lock()

    def _check(self, name):
        bad = None
        if self.closed:
            bad = f"{name} after close"
        elif name in ("abort", "close") and threading.get_ident() != self.owner:
            bad = f"{name} from a thread that is not the owner"
        with self._lock:
            self.calls.append(name)
            self.sd.timeline.append((name, id(self)))
        if bad:
            self.sd.violations.append(bad)
            raise AssertionError(bad)

    def _fire_finished(self):
        with self._lock:
            if self._finished:
                return
            self._finished = True
        if self.finished_callback:
            self.finished_callback()

    def start(self):
        self._check("start")
        if self.sd.on_start:
            self.sd.on_start(self)

    def finish(self):
        self._fire_finished()

    def abort(self, ignore_errors=True):
        self._check("abort")
        self._fire_finished()

    def close(self, ignore_errors=True):
        self._check("close")
        self.closed = True
        self._fire_finished()


# A sounddevice module stand-in with only OutputStream (no play/wait/stop)
def _strict_sd(on_start=None):
    class CallbackAbort(Exception):
        pass

    sd = SimpleNamespace(streams=[], violations=[], timeline=[], on_start=on_start,
                         CallbackAbort=CallbackAbort)

    def _open(**kw):
        s = _StrictStream(sd, **kw)
        sd.streams.append(s)
        sd.timeline.append(("open", id(s)))
        return s

    sd.OutputStream = _open
    return sd


# ============================================================
# AUDIO LEVELS TESTS
# ============================================================

@pytest.mark.parametrize("rms, width, want", [
    (0, 2, 0.0), (-5, 2, 0.0), (10, 2, 0.0),                # silence and room noise
    (32767, 2, 1.0), (6000, 2, 1.0),                          # loud speech is clamped
    (None, 2, 0.0), (100, "x", 0.0),
])
def test_mic_level_maps_rms_to_zero_to_one(rms, width, want):
    from core.api import mic_level

    assert mic_level(rms, width) == pytest.approx(want)


def test_mic_level_is_linear_in_dbfs_between_floor_and_top():
    import math
    from core import api as api_mod

    mid_db = (api_mod.MIC_LEVEL_FLOOR_DB + api_mod.MIC_LEVEL_TOP_DB) / 2
    rms = 32768 * 10 ** (mid_db / 20)
    assert api_mod.mic_level(rms, 2) == pytest.approx(0.5, abs=1e-3)
    assert 0 < api_mod.mic_level(rms / 4, 2) < 0.5 < api_mod.mic_level(rms * 2, 2) < 1
    assert api_mod.mic_level(rms * 256, 3) == pytest.approx(0.5, abs=1e-3)   # 24-bit
    assert not math.isnan(api_mod.mic_level(1e-300, 2))


def test_the_proxy_reports_each_chunk_level_and_zero_on_close():
    levels = []
    real = _Stream("qLq")
    rec = sr.Recognizer()
    rec.energy_threshold = 300
    p = _StoppableStream(real, threading.Event(), rec, 2, on_level=levels.append)
    for _ in range(3):
        p.read(1024)
    assert levels == [0.0, 1.0, 0.0] and p.speech is True     # speech detection unchanged
    p.close()
    assert levels[-1] == 0.0 and real.closed


def test_a_failing_level_callback_never_breaks_the_listen():
    def boom(_v):
        raise RuntimeError("x")

    rec = sr.Recognizer()
    rec.energy_threshold = 300
    p = _StoppableStream(_Stream("L"), threading.Event(), rec, 2, on_level=boom)
    assert p.read(1024) == LOUD and p.speech is True
    p.close()


def test_a_push_to_talk_listen_sets_the_level_and_resets_it_after(monkeypatch):
    seen = []
    api = _second_press_api(monkeypatch, [], heard=["open notepad"])
    stream = _Stream("qqLLLLLLLL", press_at=5, press=lambda: seen.append(api.mic_level_now()))
    api.microphone.streams = [stream]
    assert api.mic_level_now() == 0.0
    api.push_to_talk()
    assert seen == [1.0]                          # read 5 sees chunk 4 (speech)
    assert api.mic_level_now() == 0.0             # the listen is over
    assert api.audio_level()["mic"] == 0.0


def test_a_failed_listen_resets_the_level(monkeypatch):
    api = _second_press_api(monkeypatch, [])
    api._set_mic_level(0.8)

    def broken(*_a, **_k):
        raise OSError("device gone")

    api.ptt_recognizer.listen = broken
    api.microphone.streams = [_Stream("LLL")]
    api.push_to_talk()
    assert api.mic_level_now() == 0.0


def test_the_wake_loop_never_reports_a_level():
    import inspect

    src = inspect.getsource(Api._google_wake_loop)
    assert "_StoppableStream" not in src and "_set_mic_level" not in src


def test_rms_envelope_is_fifty_windows_a_second_normalized_by_the_loudest():
    import numpy as np
    from core.tts import ENVELOPE_HZ, rms_envelope

    rate = 24000
    step = rate // ENVELOPE_HZ
    data = np.concatenate([np.zeros(step), 0.5 * np.ones(step), 0.25 * np.ones(step // 2)])
    assert rms_envelope(data.astype("float32"), rate) == pytest.approx((0.0, 1.0, 0.5))
    stereo = np.stack([data, data], axis=1).astype("float32")
    assert rms_envelope(stereo, rate) == pytest.approx((0.0, 1.0, 0.5))
    assert rms_envelope(np.zeros(step * 2, dtype="float32"), rate) == (0.0, 0.0)
    assert rms_envelope([], rate) == () and rms_envelope(data, 0) == ()


def test_tts_level_follows_the_envelope_while_playing():
    t = _level_tts()
    assert t.level() == 0.0                                    # nothing plays
    t._play = ((0.2, 1.0, 0.4), 100.0)
    assert t.level(now=100.0) == 0.2
    assert t.level(now=100.0 + 1.5 / 50) == 1.0
    assert t.level(now=100.0 + 2.5 / 50) == 0.4
    assert t.level(now=100.0 + 1.0) == 0.0                     # past the end
    assert t.level(now=99.0) == 0.0                            # before the start
    t._fallback_speaking = True
    assert t.level() is None                                   # pyttsx3: no samples


def test_neural_playback_is_unchanged_and_exposes_its_level(monkeypatch):
    import numpy as np
    from core import tts as tts_mod

    t = _level_tts()
    t._cv, t._generation, t._gender = threading.Condition(), 0, "none"
    t._sounddevice_playing = threading.Event()
    rate = 1000
    data = np.concatenate([np.zeros(20), np.ones(20)]).astype("float32")
    sd = _FakeSd(t, at=(0.0, 0.03))

    class _Comm:
        def __init__(self, *_a, **_k):
            pass

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}

    monkeypatch.setattr(tts_mod, "edge_tts", SimpleNamespace(Communicate=_Comm), raising=False)
    monkeypatch.setattr(tts_mod, "sf", SimpleNamespace(read=lambda *_a, **_k: (data, rate)),
                        raising=False)
    monkeypatch.setattr(tts_mod, "sd", sd)
    t._neural("hello", 0)
    assert len(sd.played) == 1 and sd.played[0][0] is data and sd.played[0][1] == rate
    assert sd.seen == [0.0, 1.0]                               # quiet, then the loud half
    assert t._play is None and t.level() == 0.0                # over: nothing plays
    assert not t._sounddevice_playing.is_set()
    assert sd.sd.streams[0].calls == ["start", "close"] and not sd.sd.violations


def test_the_fallback_voice_has_no_level_while_it_speaks():
    t = _level_tts()
    seen = []
    t._cv, t._generation = threading.Condition(), 0
    t._engine = SimpleNamespace(say=lambda _x: None,
                                runAndWait=lambda: seen.append(t.level()))
    t._engine_failed = False
    t._fallback("hello", 0)
    assert seen == [None] and t.level() == 0.0


@pytest.mark.parametrize("tts, want", [
    (None, {"mic": 0.25, "tts": 0.0}),
    (SimpleNamespace(level=lambda: 0.75), {"mic": 0.25, "tts": 0.75}),
    (SimpleNamespace(level=lambda: None), {"mic": 0.25, "tts": None}),
    (SimpleNamespace(speaking=True), {"mic": 0.25, "tts": 0.0}),          # no level()
])
def test_audio_level_reports_the_mic_and_the_voice(tts, want):
    api = Api.__new__(Api)
    if tts is not None:
        api.tts = tts
    api._set_mic_level(0.25)
    assert api.audio_level() == want
    api._set_mic_level(7)
    assert api.audio_level()["mic"] == 1.0                     # clamped
    api._set_mic_level("bad")
    assert api.audio_level()["mic"] == 0.0


def test_audio_level_never_raises_or_prints(capsys):
    def boom():
        raise RuntimeError("x")

    api = Api.__new__(Api)
    api.tts = SimpleNamespace(level=boom)
    assert api.audio_level() == {"mic": 0.0, "tts": 0.0}
    assert capsys.readouterr().out == ""


# ============================================================
# VOICE FALLBACK
# ============================================================

# comtypes' generated-module cache (the pyttsx3 Windows voice), the one
# edge-tts retry, the once-only "no voice" message and the dropped count.

def _fake_comtypes(path):
    return SimpleNamespace(gen_dir="site"), SimpleNamespace(__path__=list(path))


def test_comtypes_cache_goes_first_and_becomes_the_write_target(tmp_path):
    from core import config
    client, gen = _fake_comtypes(["C:/site/comtypes/gen"])
    folder = str(tmp_path / "cache")
    assert config.configure_comtypes_cache(folder, comtypes_client=client, gen_package=gen) == "dir"
    assert gen.__path__ == [folder, "C:/site/comtypes/gen"] and client.gen_dir == folder
    assert config.configure_comtypes_cache(folder, comtypes_client=client, gen_package=gen) == "dir"
    assert gen.__path__ == [folder, "C:/site/comtypes/gen"]               # no duplicate


def test_comtypes_cache_falls_back_to_memory_when_nothing_is_writable(tmp_path, monkeypatch):
    from core import config
    monkeypatch.setattr(config, "dir_is_writable", lambda _f: False)
    client, gen = _fake_comtypes(["C:/site/comtypes/gen"])
    folder = str(tmp_path / "cache")
    assert config.configure_comtypes_cache(folder, comtypes_client=client, gen_package=gen) == "memory"
    assert client.gen_dir is None and folder not in gen.__path__
    client, gen = _fake_comtypes([folder, "C:/site/comtypes/gen"])
    assert config.configure_comtypes_cache(folder, memory_only=True, comtypes_client=client,
                                           gen_package=gen) == "memory"
    assert gen.__path__ == ["C:/site/comtypes/gen"] and client.gen_dir is None


def test_comtypes_cache_from_another_version_is_moved_aside_not_deleted(tmp_path):
    from core import config
    folder = tmp_path / "cache"
    (folder / "__pycache__").mkdir(parents=True)
    (folder / "_944DE083_0_1_0.py").write_text("old", encoding="utf-8")
    (folder / config.COMTYPES_STAMP).write_text("1.4.0", encoding="utf-8")
    client, gen = _fake_comtypes(["C:/site/comtypes/gen"])
    assert config.configure_comtypes_cache(str(folder), comtypes_client=client, gen_package=gen,
                                           version="1.4.15") == "dir"
    assert sorted(os.listdir(folder)) == sorted([config.COMTYPES_STAMP, config.COMTYPES_STALE_DIR])
    [kept] = os.listdir(folder / config.COMTYPES_STALE_DIR)
    assert kept.startswith("1.4.0-")
    assert sorted(os.listdir(folder / config.COMTYPES_STALE_DIR / kept)) == [
        "_944DE083_0_1_0.py", "__pycache__"]                              # moved, never deleted
    assert (folder / config.COMTYPES_STAMP).read_text(encoding="utf-8") == "1.4.15"
    # Same version again: nothing moves. Modules with no stamp count as unknown.
    (folder / "_new.py").write_text("new", encoding="utf-8")
    assert config.retire_stale_comtypes_cache(str(folder), "1.4.15") is False
    (folder / config.COMTYPES_STAMP).unlink()
    assert config.retire_stale_comtypes_cache(str(folder), "1.4.15") is True
    assert any(n.startswith("unknown-") for n in os.listdir(folder / config.COMTYPES_STALE_DIR))
    # An empty cache is only stamped; an unknown version changes nothing.
    empty = tmp_path / "empty"
    empty.mkdir()
    assert config.retire_stale_comtypes_cache(str(empty), "1.4.15") is False
    assert os.listdir(empty) == [config.COMTYPES_STAMP]
    assert config.retire_stale_comtypes_cache(str(empty), None) is False


def test_comtypes_cache_is_a_quiet_no_op_off_windows(monkeypatch, capsys):
    from core import config
    monkeypatch.setattr(config.sys, "platform", "linux")
    assert config.configure_comtypes_cache() == ""
    assert capsys.readouterr().out == ""


# Every way in (the app's entry module, a tools script importing core.*)
# must point comtypes at the user cache BEFORE pywinauto is imported: a fresh
# interpreter with an import hook that stops the process the moment anything
# asks for pywinauto and reports where comtypes would write then.
_IMPORT_ORDER_PROBE = r"""
import json, os, sys
class Watch:
    def find_spec(self, name, path=None, target=None):
        if name == "pywinauto" or name.startswith("pywinauto."):
            client = sys.modules.get("comtypes.client")
            print(json.dumps({"gen_dir": getattr(client, "gen_dir", "comtypes.client not imported")}))
            sys.stdout.flush()
            os._exit(0)
        return None
sys.meta_path.insert(0, Watch())
sys.path.insert(0, sys.argv[1])
import importlib
importlib.import_module(sys.argv[2])
print(json.dumps({"gen_dir": "pywinauto never imported"}))
"""


@pytest.mark.skipif(sys.platform != "win32", reason="comtypes and pywinauto are Windows only")
@pytest.mark.parametrize("entry", ["assistant", "core.api", "core.enhanced_utils"])
def test_comtypes_cache_is_set_before_pywinauto_is_imported(tmp_path, entry):
    import subprocess
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ, USERPROFILE=str(tmp_path), HOME=str(tmp_path))
    out = subprocess.run([sys.executable, "-c", _IMPORT_ORDER_PROBE, repo, entry], cwd=str(tmp_path),
                         env=env, capture_output=True, text=True, timeout=120)
    last = [line for line in out.stdout.splitlines() if line.startswith("{")]
    assert last, out.stderr[-2000:]
    got = json.loads(last[-1])["gen_dir"]
    assert got == str(tmp_path / "MistAI" / "comtypes_cache"), got


def test_writability_is_probed_with_a_real_file_not_os_access(tmp_path, monkeypatch):
    import tempfile
    from core import config
    assert config.dir_is_writable(str(tmp_path)) and os.listdir(tmp_path) == []   # probe removed

    def denied(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tempfile, "mkstemp", denied)
    monkeypatch.setattr(os, "access", lambda *_a: True)      # what fooled comtypes
    assert not config.dir_is_writable(str(tmp_path))


def _fallback_tts(monkeypatch, inits, repaired):
    import sys
    from core import tts as tts_mod
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._engine, t._engine_failed, t._fallback_warned = None, False, False
    errors = []
    t._on_error = errors.append
    monkeypatch.setattr(tts_mod, "configure_comtypes_cache", lambda **_k: "dir")
    monkeypatch.setattr(tts_mod, "_repair_speech_cache", lambda: repaired.append(1) or "dir")

    def init():
        result = inits.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setitem(sys.modules, "pyttsx3", SimpleNamespace(init=init))
    return t, errors


def test_a_broken_speech_cache_is_repaired_and_the_init_retried_once(monkeypatch, capsys):
    engine = SimpleNamespace(setProperty=lambda *_a: None)
    repaired = []
    t, errors = _fallback_tts(monkeypatch, [SyntaxError("bad cache"), engine], repaired)
    assert t._ensure_engine() is True and t._engine is engine
    assert repaired == [1] and errors == []
    out = capsys.readouterr().out
    assert "init failed (SyntaxError)" in out and "after a cache repair" in out
    assert "bad cache" not in out                                  # type names only


def test_no_working_voice_is_reported_once_with_one_clear_message(monkeypatch):
    from core import tts as tts_mod
    repaired = []
    t, errors = _fallback_tts(monkeypatch, [PermissionError(13, "x"), PermissionError(13, "x")],
                              repaired)
    assert t._ensure_engine() is False and t._engine_failed
    assert t._ensure_engine() is False                             # no second init, no 2nd message
    assert errors == [tts_mod.NeuralTTS.NO_ENGINE_MESSAGE] and repaired == [1]
    assert "on screen" in errors[0]


def test_the_cache_repair_rebuilds_on_disk_then_in_memory(monkeypatch):
    from core import tts as tts_mod
    modes, calls = [], []
    monkeypatch.setattr(tts_mod, "configure_comtypes_cache",
                        lambda **k: modes.append(k) or "memory")

    def create(progid):
        calls.append(progid)
        if len(calls) == 1:
            raise PermissionError(13, "denied")

    assert tts_mod._repair_speech_cache(create=create, load=lambda _n: None) == "memory"
    assert calls == ["SAPI.SpVoice", "SAPI.SpVoice"] and modes == [{"memory_only": True}]
    assert tts_mod._repair_speech_cache(create=lambda _p: 1 / 0, load=lambda _n: None) == ""


def _neural_engine(monkeypatch, results):
    from core import tts as tts_mod
    monkeypatch.setattr(tts_mod, "EDGE_TTS_AVAILABLE", True)
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._cv, t._generation, t._neural_down_until = threading.Condition(), 0, 0.0
    neural, fallback = [], []

    def fake_neural(text, gen, retry=False):
        neural.append(retry)
        r = results.pop(0)
        if r:
            raise r

    t._neural = fake_neural
    t._fallback = lambda text, gen: fallback.append(text)
    return t, neural, fallback


def test_edge_tts_is_retried_once_before_the_fallback(monkeypatch):
    t, neural, fallback = _neural_engine(monkeypatch, [TimeoutError(), None])
    t._speak_one(0, "hello")
    assert neural == [False, True] and fallback == [] and t._neural_down_until == 0.0
    t, neural, fallback = _neural_engine(monkeypatch, [TimeoutError(), OSError()])
    t._speak_one(0, "hello")
    assert neural == [False, True] and fallback == ["hello"] and t._neural_down_until > 0


def test_network_blocked_kind_classifies_by_type():
    import socket
    import ssl
    from core import tts as tts_mod

    class ClientConnectorError(OSError):
        pass

    class ClientSSLError(ClientConnectorError):
        pass

    class ClientConnectorCertificateError(ClientSSLError):
        pass

    assert tts_mod.network_blocked_kind(ClientConnectorCertificateError()) == "certificate"
    assert tts_mod.network_blocked_kind(ssl.SSLCertVerificationError()) == "certificate"
    assert tts_mod.network_blocked_kind(ClientConnectorError()) == "connection"
    assert tts_mod.network_blocked_kind(socket.gaierror()) == "connection"
    assert tts_mod.network_blocked_kind(ConnectionRefusedError()) == "connection"
    wrapped = RuntimeError("x")
    wrapped.__cause__ = ssl.SSLError()
    assert tts_mod.network_blocked_kind(wrapped) == "certificate"
    assert tts_mod.network_blocked_kind(TimeoutError()) == ""
    assert tts_mod.network_blocked_kind(OSError()) == ""


def test_a_blocked_network_skips_the_retry_and_says_so_once(monkeypatch, capsys):
    import ssl
    t, neural, fallback = _neural_engine(monkeypatch, [ssl.SSLCertVerificationError()])
    told = []
    t._on_error = told.append
    t._speak_one(0, "hello")
    assert neural == [False] and fallback == ["hello"]
    assert told == [t.BLOCKED_MESSAGE] and "blocked on this network" in t.BLOCKED_MESSAGE
    from core import tts as tts_mod
    assert t._neural_down_until > tts_mod.time.monotonic() + t.NEURAL_COOLDOWN
    # Cooling down: straight to the built-in voice, no network, no message.
    t._speak_one(0, "again")
    assert neural == [False] and fallback == ["hello", "again"] and len(told) == 1
    # A later probe that is blocked again stays silent.
    t._neural_down_until = 0.0
    t._neural = lambda text, gen, retry=False: (_ for _ in ()).throw(ConnectionRefusedError())
    t._speak_one(0, "third")
    assert len(told) == 1 and fallback[-1] == "third"
    assert "connection error (ConnectionRefusedError) -- no retry" in capsys.readouterr().out


def test_a_timeout_then_a_blocked_retry_counts_as_blocked(monkeypatch):
    t, neural, fallback = _neural_engine(monkeypatch, [TimeoutError(), ConnectionRefusedError()])
    told = []
    t._on_error = told.append
    t._speak_one(0, "hello")
    assert neural == [False, True] and fallback == ["hello"] and told == [t.BLOCKED_MESSAGE]


def test_the_retry_uses_the_short_timeouts(monkeypatch):
    from core import tts as tts_mod
    seen = []

    class _Comm:
        def __init__(self, text, voice, connect_timeout=None):
            seen.append(connect_timeout)

        async def stream(self):
            if False:
                yield {}

    monkeypatch.setattr(tts_mod, "edge_tts", SimpleNamespace(Communicate=_Comm), raising=False)
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._gender = "none"
    for retry in (False, True):
        with pytest.raises(RuntimeError, match="no audio"):
            t._neural("hi", 0, retry=retry)
    assert seen == [tts_mod.NeuralTTS.NEURAL_CONNECT_S, tts_mod.NeuralTTS.RETRY_CONNECT_S]
    assert tts_mod.NeuralTTS.RETRY_TIMEOUT_S < tts_mod.NeuralTTS.NEURAL_TIMEOUT_S


def test_dropped_utterances_are_counted():
    from core import tts as tts_mod
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._cv, t._outstanding, t.dropped, t._q = threading.Condition(), 1, 0, tts_mod.Queue()
    t._q.put((0, "hello"))

    def no_engine(_gen, _text):
        raise RuntimeError("no fallback engine")

    t._speak_one = no_engine
    threading.Thread(target=t._worker, daemon=True).start()
    assert t.wait_until_done(timeout=5)
    assert t.dropped == 1 and tts_mod.dropped_count(t) == 1
    assert tts_mod.dropped_count(SimpleNamespace()) == 0
    assert tts_mod.dropped_count(SimpleNamespace(dropped=object())) == 0


def test_no_engine_is_true_only_when_both_voices_are_down(monkeypatch):
    from core import tts as tts_mod
    monkeypatch.setattr(tts_mod, "EDGE_TTS_AVAILABLE", True)
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._engine_failed, t._neural_down_until = False, 0.0
    assert not t.no_engine
    t._engine_failed = True
    assert not t.no_engine                                     # the online voice may still work
    t._neural_down_until = tts_mod.time.monotonic() + 60
    assert t.no_engine


# ============================================================
# WELCOME HOME PHRASES
# ============================================================

# core/greeting.py phrase matching: general normalization (case, punctuation,
# apostrophe variants, contractions with or without the apostrophe, an
# optional leading wake word), whole utterance only, selected trigger only.


# ============================================================
# WELCOME HOME PHRASE TESTS
# ============================================================

def _wh(saved=None):
    from core import greeting

    return greeting.settings_from_saved(saved)


@pytest.mark.parametrize("heard", [
    "I'm home", "i'm home", "I'M HOME!", "Im home", "im home.", "I am home",
    "I’m home", "I`m home", "i´m home", "  I'm   home  ", "...I'm home?!",
])
def test_im_home_variants_match(heard):
    from core.greeting import phrase_matches

    assert phrase_matches(_wh(), heard) == "preset"


@pytest.mark.parametrize("heard", [
    "Daddy's home", "daddys home", "Daddy is home", "DADDY’S HOME", "Daddy's home!",
    "daddy s home",
])
def test_daddys_home_variants_match_only_when_selected(heard):
    from core.greeting import phrase_matches

    if heard == "daddy s home":          # a stray space is a different word sequence
        assert phrase_matches(_wh({"preset": "daddy"}), heard) is None
        return
    assert phrase_matches(_wh({"preset": "daddy"}), heard) == "preset"
    assert phrase_matches(_wh(), heard) is None                       # "I'm home" selected
    assert phrase_matches(_wh({"preset": "mommy"}), heard) is None


@pytest.mark.parametrize("heard", [
    "", "home", "I'm", "I'm home sick, email my teacher", "when I'm home remind me",
    "I'm not home", "I'm home I'm home", "I'm homeless", "Mommy's home", "I'm going home",
    # No wake-word lead-in any more: the whole utterance must be the phrase.
    "Mist, I'm home", "mist i'm home", "Hey Mist, I'm home.",
])
def test_non_matches(heard):
    from core.greeting import phrase_matches

    assert phrase_matches(_wh(), heard) is None


def test_custom_phrase_replaces_the_preset_and_matches_its_variants():
    from core.greeting import phrase_matches

    s = _wh({"preset": "daddy", "custom_phrase": "Honey, I'm home"})
    for heard in ("honey im home", "Honey I am home!", "Honey, I'm home."):
        assert phrase_matches(s, heard) == "custom"
    assert phrase_matches(s, "Daddy's home") is None
    s = _wh({"custom_phrase": "Honey im home"})          # typed without the apostrophe
    assert phrase_matches(s, "Honey, I'm home") == "custom"
    assert phrase_matches(s, "Honey I am home") == "custom"


def test_feature_off_never_matches():
    from core.greeting import phrase_matches

    assert phrase_matches(_wh({"enabled": False}), "I'm home") is None
    assert phrase_matches(None, "I'm home") is None


def test_phrase_tokens_expand_contractions_generally():
    from core.greeting import phrase_tokens

    assert phrase_tokens("Daddy's home") == ["daddy", "is", "home"]
    assert phrase_tokens("We're back, aren't we") == ["we", "are", "back", "are", "not", "we"]
    assert phrase_tokens("Mist, I'm home") == ["mist", "i", "am", "home"]   # no lead-in strip


# ============================================================
# WELCOME HOME SPOKEN TRIGGER
# ============================================================

# Push-to-talk (through ask_mistai, before the router) and the listening loop
# (the selected phrase, the whole utterance, is the only thing it acts on).
# Feature off, or a bare Api without a database: nothing is triggered.


# ============================================================
# WELCOME HOME SPOKEN TRIGGER HELPERS
# ============================================================

def _wake_welcome_api(monkeypatch, transcripts, saved=None, with_memory=True):
    """The real listening loop (_make_api) with a profile store; records
    welcome triggers instead of running them, and anything sent to ask_mistai."""
    api = _make_api(monkeypatch, transcripts, [300])
    rows = {} if saved is None else {"welcome_home": json.dumps(saved)}
    if with_memory:
        api.memory = SimpleNamespace(get_profile=lambda k, d=None: rows.get(k, d))
    api.triggered, api.asked = [], []
    api._welcome_trigger = lambda source, kind="preset", heard_at=None:         api.triggered.append((source, kind))
    api.ask_mistai = lambda *a, **k: api.asked.append(a)
    api._voice_start = lambda *a, **k: None
    api._voice_mark = lambda *a, **k: None
    monkeypatch.setattr(api_mod.threading, "Thread", _InlineThread)
    return api


# ============================================================
# WELCOME HOME SPOKEN TRIGGER TESTS
# ============================================================

def test_wake_loop_hears_the_phrase_without_the_wake_word(monkeypatch):
    api = _wake_welcome_api(monkeypatch, ["i'm home"])
    api._google_wake_loop()
    assert api.triggered == [("wake", "preset")] and api.asked == []


def test_wake_loop_phrase_after_mist_is_not_the_phrase(monkeypatch):
    api = _wake_welcome_api(monkeypatch, ["mist i'm home"])
    api._google_wake_loop()
    assert api.triggered == [] and api.asked == []


def test_wake_loop_other_speech_reaches_nothing(monkeypatch):
    api = _wake_welcome_api(monkeypatch, ["mist open notepad please", "daddy's home",
                                          "open notepad"])
    api._google_wake_loop()
    assert api.triggered == [] and api.asked == []      # no wake word, no voice turn


@pytest.mark.parametrize("saved,with_memory", [({"enabled": False}, True), (None, False)])
def test_wake_loop_feature_off_drops_the_phrase(monkeypatch, saved, with_memory):
    api = _wake_welcome_api(monkeypatch, ["i'm home", "mist i'm home"], saved=saved,
                            with_memory=with_memory)
    api._google_wake_loop()
    assert api.triggered == [] and api.asked == []


def test_wake_loop_phrase_is_ignored_while_a_task_runs(monkeypatch):
    api = _wake_welcome_api(monkeypatch, ["i'm home"])
    spins = []

    def sleep(_s):                       # the loop waits for the task; end it after a few
        spins.append(1)
        if len(spins) == 5:
            api._wake_shutdown.set()

    monkeypatch.setattr(api_mod.time, "sleep", sleep)
    api._agent_lock.acquire()
    try:
        api._google_wake_loop()
    finally:
        api._agent_lock.release()
    assert api.triggered == [] and api.asked == [] and len(spins) == 5


def test_welcome_trigger_runs_once_under_the_conversation_lock(monkeypatch):
    monkeypatch.setattr(api_mod.threading, "Thread", _InlineThread)
    api = Api.__new__(Api)
    api._conversation_lock = threading.Lock()
    runs = []

    def run(source, kind, input_mode, gated=None):
        runs.append((source, kind, input_mode, api._conversation_lock.locked()))

    api.run_welcome_home = run
    assert api._welcome_trigger("wake") is True
    assert runs == [("wake", "preset", "voice", True)]
    assert not api._conversation_lock.locked()
    assert api._welcome_trigger("clap") is False          # merged into that run
    api.__dict__.pop("_welcome_gate_state")              # a later, separate trigger
    api._conversation_lock.acquire()                     # a voice turn is active
    assert api._welcome_trigger("wake") is False and len(runs) == 1
    api._conversation_lock.release()                     # the refused claim held nothing
    assert api._welcome_trigger("wake") is True and len(runs) == 2


def test_wake_loop_phrase_after_a_clap_run_joins_it_and_reaches_nothing(monkeypatch, capsys):
    # The real wake loop and the real _welcome_trigger: a run (a clap) already
    # started, so the phrase heard next is merged: no second run, no "Yes?"
    # wake conversation, nothing for the model.
    api = _wake_welcome_api(monkeypatch, ["i'm home"], saved={})
    del api._welcome_trigger
    runs = []
    api.run_welcome_home = lambda **kw: runs.append(kw)
    assert api._welcome_trigger("clap", "clap") is True and len(runs) == 1
    api._google_wake_loop()
    assert len(runs) == 1 and api.asked == []
    assert "[WelcomeHome] merged wake into the run already in progress" in capsys.readouterr().out


def test_push_to_talk_phrase_runs_the_routine_before_the_router(monkeypatch):
    api = _ptt_api(monkeypatch, heard="I'm home")
    del api.ask_mistai                                    # the real ask_mistai
    api._welcome_open_vscode = lambda folder: (True, "")
    monkeypatch.setattr("core.planner._llm", lambda *a, **k: pytest.fail("router called"))
    assert api.push_to_talk() == {"success": True}
    assert 'handleVoiceTurn("I\'m home")' in api.events or any(
        e.startswith("handleVoiceTurn(") for e in api.events)
    assert "tts.say" in api.events
    assert any(e.startswith('handleVoiceReply(true,"Welcome home.') for e in api.events)


def test_start_listening_at_launch_is_off_by_default(monkeypatch):
    api = Api.__new__(Api)
    rows = {}
    api.memory = SimpleNamespace(get_profile=lambda k, d=None: rows.get(k, d))
    started = []
    api.start_wake_word_detection = lambda: started.append(1)
    assert api.start_listening_at_launch() is False and started == []
    rows["welcome_home"] = json.dumps({"listen_at_launch": True})
    api._welcome_cache = None
    assert api.start_listening_at_launch() is True and started == [1]


def test_wake_status_reports_clap_only_and_the_disclosure():
    api = Api.__new__(Api)
    api.wake_word_active = True
    rows = {"welcome_home": json.dumps({"clap_only": True})}
    api.memory = SimpleNamespace(get_profile=lambda k, d=None: rows.get(k, d))
    s = api.get_wake_word_status()
    assert s["active"] and s["claps_only"] and s["disclosure"] == Api.CLAP_ONLY_DISCLOSURE
    rows["welcome_home"] = json.dumps({"clap_only": True, "enabled": False})
    api._welcome_cache = None
    s = api.get_wake_word_status()
    assert not s["claps_only"] and s["disclosure"] == Api.WAKE_DISCLOSURE


def test_floating_orb_shows_the_listening_rim_inside_the_disc():
    from core.floating_orb import OrbBridge
    from ui.html import ORB_HTML, orb_css

    api = SimpleNamespace(wake_word_active=True, _agent_lock=threading.Lock(),
                          tts=SimpleNamespace(speaking=False), _ptt_wants_mic=lambda: False)
    orb = SimpleNamespace(state=lambda: "idle", animations_on=lambda: True)
    assert OrbBridge(api, orb).orb_state()["wake"] is True
    api.wake_word_active = False
    assert "wake" not in OrbBridge(api, orb).orb_state()
    css = orb_css()
    rule = css[css.index('.orb-wrap[data-wake="1"]'):]
    rule = rule[:rule.index("}") + 1]
    assert rule == '.orb-wrap[data-wake="1"] .disc{border:2px solid rgba(140,236,180,.95)}'
    assert "wrap.dataset.wake=(s&&s.wake)?'1':'0';" in ORB_HTML
    assert "orbWrap.dataset.wake=wakeOn?'1':'0';" in HTML


# ============================================================
# CLAP DETECTOR
# ============================================================

# core/greeting.py ClapDetector on synthetic 16-bit audio at 44.1 kHz: a clean
# double clap fires once; a single clap, a triple clap, claps too far apart,
# speech-like sound and typing bursts never fire; quiet and loud rooms; the
# sensitivity setting; the refractory period. Then the wake loop: a tap on its
# own stream (no second stream), clap clips never sent to the speech
# service, and clap-only mode that never calls it at all.


# ============================================================
# CLAP DETECTOR SYNTHETIC AUDIO
# ============================================================

CLAP_RATE = 44100


def _np():
    return pytest.importorskip("numpy")


def _room(sec, std, seed=1):
    np = _np()
    return np.random.default_rng(seed).normal(0, std, int(sec * CLAP_RATE))


def _clap(std, seed, tau=0.008, length=0.06):
    np = _np()
    n = int(length * CLAP_RATE)
    return np.random.default_rng(seed).normal(0, std, n) * np.exp(-np.arange(n) / CLAP_RATE / tau)


def _add(sig, burst, at):
    i = int(at * CLAP_RATE)
    sig[i:i + len(burst)] += burst[:max(0, len(sig) - i)]
    return sig


def _speech(sec, std, seed=5):
    """Syllable-like bursts (~140 ms) of a voiced carrier, 3.5 per second."""
    np = _np()
    n = int(sec * CLAP_RATE)
    t = np.arange(n) / CLAP_RATE
    env = np.clip(np.sin(2 * np.pi * 3.5 * t), 0, None) ** 0.5
    carrier = (np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 360 * t)
               + np.random.default_rng(seed).normal(0, .3, n))
    return carrier * env * std


def _typing(sec, std, keys_per_s=7, seed=6):
    """Keyboard-like clicks: very short sharp bursts at a typing rate."""
    np = _np()
    rng = np.random.default_rng(seed)
    sig, t = np.zeros(int(sec * CLAP_RATE)), 0.2
    while t < sec - 0.05:
        _add(sig, _clap(std, int(t * 1000), tau=0.0015, length=0.01), t)
        t += rng.uniform(0.6, 1.4) / keys_per_s
    return sig


def _pcm(sig):
    np = _np()
    return np.clip(sig, -32768, 32767).astype(np.int16).tobytes()


def _detect(sig, sensitivity="medium", chunk=2048):
    from core.greeting import ClapDetector

    det, data, hits = ClapDetector(sensitivity), _pcm(sig), []
    for k in range(0, len(data), chunk):
        hit = det.feed(data[k:k + chunk], 2, CLAP_RATE)
        if hit:
            hits.append(hit)
    return hits, det


def _double(room_std=30, clap_std=8000, gap=0.45, sec=3.0):
    return _add(_add(_room(sec, room_std), _clap(clap_std, 2), 1.0), _clap(clap_std, 3), 1.0 + gap)


# ============================================================
# CLAP DETECTOR TESTS
# ============================================================

@pytest.mark.parametrize("room_std", [30, 600])          # a quiet and a loud room
def test_a_clean_double_clap_fires_once(room_std):
    hits, det = _detect(_double(room_std=room_std, clap_std=9000))
    assert len(hits) == 1 and det.clap_events == 2 and det.other_events == 0
    assert 0.40 <= hits[0]["gap"] <= 0.50 and hits[0]["peak_db"] > -6


@pytest.mark.parametrize("gap", [0.25, 0.85])
def test_the_gap_window_edges(gap):
    assert len(_detect(_double(gap=gap))[0]) == 1


def test_a_single_clap_never_fires():
    hits, det = _detect(_add(_room(3, 30), _clap(8000, 2), 1.0))
    assert hits == [] and det.clap_events == 1


@pytest.mark.parametrize("gap", [0.1, 1.2])
def test_claps_too_close_or_too_far_apart_do_not_fire(gap):
    assert _detect(_double(gap=gap))[0] == []


def test_a_triple_clap_or_applause_does_not_fire():
    sig = _add(_double(), _clap(8000, 4), 1.85)
    assert _detect(sig)[0] == []
    applause = _room(3, 30)
    for i in range(12):
        _add(applause, _clap(7000, 10 + i), 0.5 + i * 0.15)
    assert _detect(applause)[0] == []


@pytest.mark.parametrize("room_std", [30, 600])
def test_speech_like_sound_never_fires(room_std):
    for sens in ("low", "medium", "high"):
        hits, det = _detect(_room(4, room_std) + _speech(4, 6000), sens)
        assert hits == [] and det.clap_events == 0


@pytest.mark.parametrize("key_std", [600, 6000])          # soft and loud keyboards
def test_typing_bursts_never_fire(key_std):
    for sens in ("low", "medium", "high"):
        assert _detect(_room(4, 30) + _typing(4, key_std), sens)[0] == []


def test_sensitivity_trades_soft_claps_for_fewer_false_alarms():
    soft = _double(clap_std=1500)                            # a soft double clap
    assert _detect(soft, "high")[0] and _detect(soft, "medium")[0]
    assert _detect(soft, "low")[0] == []
    loud_room = _double(room_std=600, clap_std=9000)
    assert _detect(loud_room, "medium")[0] and _detect(loud_room, "low")[0] == []
    from core.greeting import ClapDetector

    assert ClapDetector("bogus").sensitivity == "medium"


def test_refractory_period_ignores_a_second_double_clap_right_after():
    sig = _add(_add(_double(sec=6.0), _clap(8000, 7), 2.6), _clap(8000, 8), 3.0)
    assert len(_detect(sig)[0]) == 1                         # within 3 s of the first
    sig = _add(_add(_double(sec=8.0), _clap(8000, 7), 5.0), _clap(8000, 8), 5.4)
    assert len(_detect(sig)[0]) == 2                         # after it: fires again


def test_chunk_size_does_not_change_the_result():
    sig = _double()
    for chunk in (512, 2048, 4096, 1000):                    # 1000 bytes: frames split across chunks
        assert len(_detect(sig, chunk=chunk)[0]) == 1


def test_detector_keeps_numbers_only():
    _hits, det = _detect(_double())
    kept = [v for v in vars(det).values() if isinstance(v, (bytes, bytearray))]
    assert all(len(v) < 2 * int(CLAP_RATE * 0.01) for v in kept)   # at most a partial 10 ms frame


def test_cost_meter_logs_numbers_only(capsys):
    from core.greeting import CostMeter

    m = CostMeter()
    for _ in range(CostMeter.FIRST_REPORT):
        m.add(0.00001)
    out = capsys.readouterr().out
    assert out.startswith("[Clap] cost: avg 0.010 ms per chunk over 500 chunks")


# ============================================================
# CLAP WAKE LOOP HELPERS
# ============================================================

class _ClapStream:
    """A microphone stream over a fixed PCM buffer, shared across passes."""

    def __init__(self, source):
        self.source = source
        self.closed = 0

    def read(self, size):
        return self.source.take(size * 2)

    def close(self):
        self.closed += 1


class _ClapSource:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def take(self, n):
        out = self.data[self.pos:self.pos + n]
        self.pos += len(out)
        return out


class _ClapMic:
    SAMPLE_WIDTH, SAMPLE_RATE, CHUNK = 2, CLAP_RATE, 1024

    def __init__(self, data):
        self.source = _ClapSource(data)
        self.opened = 0
        self.stream = None

    def __enter__(self):
        self.opened += 1
        self.raw = _ClapStream(self.source)
        self.stream = self.raw
        return self

    def __exit__(self, *a):
        self.stream.close()
        self.stream = None
        return False


def _clap_loop_api(monkeypatch, sig, saved=None, transcripts=()):
    """The real wake loop over synthetic audio: listen() reads the (tapped)
    stream until it ends or ~3 s; recognize_google is counted."""
    api = _make_api(monkeypatch, list(transcripts), [300])
    rows = {} if saved is None else {"welcome_home": json.dumps(saved)}
    api.memory = SimpleNamespace(get_profile=lambda k, d=None: rows.get(k, d))
    api.microphone = _ClapMic(_pcm(sig))
    api.sent, api.triggered, api.streams = [], [], []

    def trigger(source, kind="preset", heard_at=None):
        api.triggered.append((source, kind))
        api._wake_shutdown.set()

    api._welcome_trigger = trigger
    api._ptt_waiting = threading.Event()
    rec_cls = api_mod.sr.Recognizer

    class TapRec(rec_cls):
        def listen(self, src, timeout=None, phrase_time_limit=None):
            api.streams.append(src.stream)
            for _ in range(130):                      # ~3 s of chunks
                if not src.stream.read(src.CHUNK):
                    break
            if api.microphone.source.pos >= len(api.microphone.source.data):
                api._wake_shutdown.set()
            return sr.AudioData(b"\x00\x00" * 1600, 16000, 2)

        def recognize_google(self, audio):
            api.sent.append(1)
            return super().recognize_google(audio)

    monkeypatch.setattr(api_mod.sr, "Recognizer", TapRec)
    return api


# ============================================================
# CLAP WAKE LOOP TESTS
# ============================================================

def test_wake_loop_tap_turns_a_double_clap_into_the_routine_and_sends_nothing(monkeypatch, capsys):
    api = _clap_loop_api(monkeypatch, _double(sec=4.0))
    api._google_wake_loop()
    assert api.triggered == [("clap", "clap")]
    assert api.sent == []                                   # the clap clip never reached Google
    from core.greeting import ClapTap

    assert all(isinstance(st, ClapTap) for st in api.streams)
    assert api.microphone.raw.closed == 1 or api.microphone.opened >= 1   # the real stream closed
    out = capsys.readouterr().out
    assert re.search(r"\[Clap\] detected peak=-?\d+\.\ddBFS gap=0\.4\ds", out)
    assert "[Clap] listening on the wake loop's stream (44100 Hz, 1024-sample chunks" in out


def test_wake_loop_clip_of_a_single_clap_is_not_sent(monkeypatch, capsys):
    api = _clap_loop_api(monkeypatch, _add(_room(2.5, 30), _clap(8000, 2), 1.0))
    api._google_wake_loop()
    assert api.triggered == [] and api.sent == []
    assert "[Clap] clip not sent (clap-like sounds only)" in capsys.readouterr().out


def test_wake_loop_speech_is_still_sent_and_matched_as_before(monkeypatch):
    api = _clap_loop_api(monkeypatch, _room(2.5, 30) + _speech(2.5, 6000), transcripts=["hello"])
    api._google_wake_loop()
    assert api.sent and api.triggered == []


@pytest.mark.parametrize("saved,with_memory", [({"enabled": False}, True), (None, False)])
def test_wake_loop_without_the_feature_never_wraps_the_stream(monkeypatch, saved, with_memory):
    api = _clap_loop_api(monkeypatch, _double(sec=3.0), saved=saved)
    if not with_memory:
        del api.memory
    api._google_wake_loop()
    assert api.triggered == [] and api.sent                 # the clip went to Google as before
    # Only the wrapper that lets a push-to-talk press end the read: no clap tap.
    assert all(isinstance(st, _StoppableStream) and isinstance(st._stream, _ClapStream)
               for st in api.streams)


def test_clap_while_a_task_runs_is_ignored(monkeypatch):
    api = _clap_loop_api(monkeypatch, _double(sec=4.0))
    spins = []

    def sleep(_s):                       # the loop waits for the task; end it after a few
        spins.append(1)
        if len(spins) == 5:
            api._wake_shutdown.set()

    monkeypatch.setattr(api_mod.time, "sleep", sleep)
    api._agent_lock.acquire()
    try:
        api._google_wake_loop()
    finally:
        api._agent_lock.release()
    assert api.triggered == []
    assert api.streams == [] and api.sent == []          # the mic was never opened


def test_clap_only_mode_never_calls_the_speech_service(monkeypatch):
    sig = _add(_add(_room(5.0, 30) + _speech(5.0, 3000) * 0, _clap(8000, 2), 2.0), _clap(8000, 3), 2.45)
    api = _clap_loop_api(monkeypatch, sig, saved={"clap_only": True})
    monkeypatch.setattr(api_mod.Api, "CLAP_SLICE_S", 1e9)    # slices end on the data, not the clock
    reads = []
    real_pass = api._clap_only_pass

    def counted(det, meter):
        reads.append(api._mic_lock.locked())
        if api.microphone.source.pos >= len(api.microphone.source.data):
            api._wake_shutdown.set()
        return real_pass(det, meter)

    api._clap_only_pass = counted
    api._google_wake_loop()
    assert api.triggered == [("clap", "clap")]
    assert api.sent == [] and api.rec.calibrations == 0     # no Google, no calibration
    assert reads and not any(reads)                         # the mic is free between slices
    assert not api._mic_lock.locked()


def test_clap_only_pass_yields_the_mic_to_push_to_talk(monkeypatch):
    api = _clap_loop_api(monkeypatch, _room(3.0, 30), saved={"clap_only": True})
    from core.greeting import ClapDetector, CostMeter

    api._ptt_waiting.set()
    assert api._clap_only_pass(ClapDetector(), CostMeter()) is None
    assert api.microphone.opened == 0 and not api._mic_lock.locked()
    api._ptt_waiting.clear()
    api.tts.speaking = True
    assert api._clap_only_pass(ClapDetector(), CostMeter()) is None
    assert api.microphone.opened == 0


def test_clap_detector_follows_the_sensitivity_setting():
    api = Api.__new__(Api)
    state = {}
    det = api._clap_detector(state, {"enabled": True, "clap_sensitivity": "high"})
    assert det.sensitivity == "high" and state["meter"] is not None
    assert api._clap_detector(state, {"enabled": True, "clap_sensitivity": "high"}) is det
    assert api._clap_detector(state, {"enabled": True, "clap_sensitivity": "low"}).sensitivity == "low"
    assert api._clap_detector(state, {"enabled": False}) is None
    assert api._clap_detector(state, None) is None


# ============================================================
# SPOKEN ANSWER BUDGET TESTS
# ============================================================

from core.tts import (POINTER_DETAILS, POINTER_LINKS, POINTER_LIST,  # noqa: E402
                      spoken_answer)

_LONG = ("The report has three parts and covers the whole year. "
         "Sales rose in every quarter, mostly in the north. "
         "Costs stayed flat, which kept the margin high. "
         "The team expects the same next year.")
_LINKS = ("Here are the pages I found.\n"
          "1. Weather today - https://weather.example.com/today\n"
          "2. Radar map - https://www.example.org/radar")
_LIST = "You have three files:\n- notes.txt\n- plan.docx\n- budget.xlsx"


def test_full_is_exactly_the_answer():
    for text in ("Done.", _LONG, _LINKS, _LIST):
        assert spoken_answer(text, "full") == text.strip()


def test_quiet_says_nothing_except_errors():
    for text in ("Done.", _LONG, _LINKS, _LIST):
        assert spoken_answer(text, "quiet") == ""
    err = spoken_answer(_LONG, "quiet", kind="error")
    assert err and len(err.split()) <= 20


def test_a_short_answer_is_said_whole_at_every_spoken_level():
    for level in ("brief", "normal"):
        assert spoken_answer("It is 72 degrees and sunny.", level) == "It is 72 degrees and sunny."


def test_long_answers_keep_whole_sentences_within_the_budget():
    # 2026-12-14 (speech verbosity): a 32-word answer is over Brief's 15 and
    # Normal's 30 words, so each says a headline of whole sentences (Brief
    # one, Normal two); Full's 60 words hold it all.
    brief = spoken_answer(_LONG, "brief")
    normal = spoken_answer(_LONG, "normal")
    assert brief == "The report has three parts and covers the whole year."     # 10 words
    assert normal == ("The report has three parts and covers the whole year. "
                      "Sales rose in every quarter, mostly in the north.")      # 19 words
    assert spoken_answer(_LONG, "full") == _LONG
    for said in (brief, normal):
        assert said.endswith(".") and _LONG.startswith(said)


def test_a_long_single_sentence_is_never_cut_mid_sentence():
    # Was cut at a clause before 2026-12-14; now a sentence is said whole or not
    # at all: 25 words is over 1.5 x Brief's 15, so only the pointer is said;
    # Normal (30) says it whole.
    text = ("The meeting moved to Thursday afternoon at three in the large room upstairs, "
            "because the projector downstairs broke and nobody could fix it before Friday.")
    assert spoken_answer(text, "brief") == tts_mod.POINTER_ANSWER
    assert spoken_answer(text, "normal") == text


def test_links_lists_and_paths_are_never_spoken():
    said = spoken_answer(_LINKS, "brief")
    assert said == "Here are the pages I found. " + POINTER_LINKS
    assert "http" not in said and "example" not in said
    listed = spoken_answer(_LIST, "normal")
    assert listed == "You have three files. " + POINTER_LIST and "notes.txt" not in listed
    path = spoken_answer(r"I saved it. The file is at C:\Users\me\Documents\plan.txt.", "brief")
    assert path == "I saved it." and "Users" not in path         # 7 words: no pointer padding
    path = spoken_answer(r"I saved the quarterly plan for you. The file is at "
                         r"C:\Users\me\Documents\plan.txt.", "brief")
    assert path == "I saved the quarterly plan for you. " + POINTER_DETAILS
    inline = spoken_answer("Open example.com/login to sign in.", "brief")
    assert "example" not in inline and inline.endswith(POINTER_LINKS)


def test_the_models_short_line_wins_and_the_pointer_still_comes_from_the_full_answer():
    said = spoken_answer(_LINKS, "brief", short="I found two weather pages.")
    assert said == "I found two weather pages. " + POINTER_LINKS
    long_short = " ".join(["word"] * 40) + "."
    assert len(spoken_answer("x", "brief", short=long_short).split()) <= 20


def test_a_model_line_longer_than_the_answer_is_not_used():
    # 2026-12-12 "[Speech] brief: said 9 of 6 words (model line)": the done
    # parameter was longer than the 6-word answer it was meant to shorten.
    from core.tts import spoken_answer_parts

    answer = "Notes Time routine executed successfully, sir."
    said, model_line, pointer = spoken_answer_parts(
        answer, "brief", short="The Notes Time routine ran and read your clipboard, sir.")
    assert (said, model_line, pointer) == (answer, False, "")
    said, model_line, _ = spoken_answer_parts(answer, "brief", short="Routine done, sir.")
    assert said == "Routine done, sir." and model_line is True


def test_speak_answer_log_counts_add_up(monkeypatch, capsys):
    api = SimpleNamespace(speech_level=lambda: "brief", speak=lambda _t: None)
    Api.speak_answer(api, "Notes Time routine executed successfully, sir.",
                     short="The Notes Time routine ran and read your clipboard, sir.")
    out = capsys.readouterr().out
    assert "[Speech] brief: said 6 of 6 words\n" in out
    # A 2-word answer gets no pointer padding any more (2026-12-14).
    Api.speak_answer(api, "Here: https://weather.example.com/today", short="Here.")
    out = capsys.readouterr().out
    assert "said 1 of 2 words (model line)\n" in out
    Api.speak_answer(api, _LINKS, short="I found two weather pages.")
    out = capsys.readouterr().out
    assert f"said 11 of 16 words (model line, +{len(POINTER_LINKS.split())}-word pointer)" in out


def test_markup_is_dropped_before_speaking():
    assert spoken_answer("**Done.** The `file` is saved.", "brief") == "Done. The file is saved."


# ============================================================
# SPEECH NARRATION TESTS
# ============================================================
# Narration and status lines go through the speech level (core/tts.py
# NARRATION BUDGET, Api.speak_narration): Quiet none, Brief only a long task's
# "On it.", Normal major lines rate-limited and never repeated, Full as before.
# Questions, confirmations, errors and the greeting (Api.speak) always speak,
# cut any narration first, and below Full carry no URL, path or identifier.

from core import tts as tts_mod  # noqa: E402
from core.planner import expects_long_task  # noqa: E402
from core.tts import (NARRATION_GAP_S, POINTER_FILE, POINTER_ITEM,  # noqa: E402
                      NarrationGate, speakable)

_VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


class _NarrTTS:
    """Records the order of what reaches the engine: ("say", text),
    ("narr", text) and ("cut",)."""

    def __init__(self):
        self.events = []

    def say(self, text, interrupt=False):
        if text:
            self.events.append(("say", text))

    def say_narration(self, text):
        self.events.append(("narr", text))

    def cut_narration(self):
        self.events.append(("cut",))
        return 1

    def said(self, kind):
        return [e[1] for e in self.events if e[0] == kind]


def _narr_api(monkeypatch, level):
    now = [100.0]
    monkeypatch.setattr(api_mod.time, "monotonic", lambda: now[0])
    api = Api.__new__(Api)
    api.memory = SimpleNamespace(
        get_profile=lambda key, default: level if key == "speech_level" else default)
    api.tts = _NarrTTS()
    return api, now


def _multi_step_script(api, now):
    """One voice task, as the handlers narrate it: the ack, a navigation, a
    minor readout, a search, the same navigation again, a heartbeat, then a
    question, an error and the final answer."""
    api._reset_narration()
    for at, text, kw in [
        (0, api_mod.TASK_ACK_SPEECH, {"major": True, "start": True, "long_task": True}),
        (1, f"Navigating to {_VIDEO_URL}", {"major": True}),
        (2, "Clipboard: hello", {}),
        (10, "Searching for lofi beats", {"major": True}),
        (12, f"Navigating to {_VIDEO_URL}", {"major": True}),
        (25, api_mod.HEARTBEAT_SPEECH, {"major": True, "key": "heartbeat 1"}),
    ]:
        now[0] = 100.0 + at
        api.speak_narration(text, **kw)
    now[0] = 130.0
    api.speak("Which video should I play?")
    api.speak("The network dropped while loading the page.")
    api.speak_answer(f"Playing Lofi Girl. The link is {_VIDEO_URL}", short="Playing Lofi Girl.")


@pytest.mark.parametrize("level, narration", [
    ("quiet", []),
    ("brief", ["On it."]),
    ("normal", ["On it.", "Searching for lofi beats", "Still working."]),
    # Full says every line, but never a raw link (clean_for_speech).
    ("full", ["On it.", "Navigating to a link", "Clipboard: hello",
              "Searching for lofi beats", "Navigating to a link", "Still working."]),
])
def test_each_level_narrates_a_multi_step_task_by_its_rules(monkeypatch, level, narration):
    api, now = _narr_api(monkeypatch, level)
    _multi_step_script(api, now)
    assert api.tts.said("narr") == narration
    said = api.tts.said("say")
    assert said[:2] == ["Which video should I play?",            # questions and errors:
                        "The network dropped while loading the page."]   # every level
    answer = said[2:]
    if level == "quiet":
        assert answer == []
    elif level == "full":
        assert answer == ["Playing Lofi Girl. The link is a link"]
    else:
        assert answer[0].startswith("Playing Lofi Girl.") and "http" not in answer[0]


def test_brief_says_on_it_only_for_a_task_expected_to_be_long(monkeypatch):
    api, _ = _narr_api(monkeypatch, "brief")
    api._reset_narration()
    assert api.speak_narration("On it.", major=True, start=True, long_task=False) == ""
    assert api.speak_narration("On it.", major=True, start=True, long_task=True) == "On it."
    assert api.speak_narration("On it.", major=True, start=True, long_task=True) == ""  # once
    api._reset_narration()                                     # the next task
    assert api.speak_narration("On it.", major=True, start=True, long_task=True) == "On it."


@pytest.mark.parametrize("goal, long", [
    ("open notepad", False),
    ("what time is it", False),
    ("is Edge open?", False),
    ("search YouTube for lofi beats and play the first video", True),
    ("go to wikipedia and tell me what Python is", True),
    ("open notepad, write a shopping list and save it on the desktop", True),
    ("", False),
])
def test_expects_long_task(goal, long):
    assert expects_long_task(goal) is long


def test_urls_paths_and_identifiers_become_names_or_pointers():
    assert speakable("Navigating to https://en.wikipedia.org/wiki/Python") == \
        "Navigating to Wikipedia"
    assert speakable(f"Navigating to {_VIDEO_URL}") == "Navigating to Youtube"
    assert speakable("Open example.co.uk now") == "Open Example now"
    assert speakable(r"Saved to C:\Users\me\Documents\report.docx") == "Saved to report"
    assert speakable(r'Saved as "C:\Users\Bob Smith\notes.txt".') == 'Saved as "notes".'
    assert speakable(r"Saved to {desktop}\shot_20261207_101010.png") == f"Saved to {POINTER_FILE}"
    assert speakable("Last commit 3f9a2b7c1d4e") == f"Last commit {POINTER_ITEM}"
    for plain in ("Brightness set to 50%", "Version 3.13 and 1/2", "Reply to a@b.com"):
        assert speakable(plain) == plain


def test_below_full_no_spoken_line_carries_a_url_or_path(monkeypatch):
    for level in ("quiet", "brief", "normal"):
        api, _ = _narr_api(monkeypatch, level)
        api.speak(r"I could not open C:\Users\me\Secret Plans\budget.xlsx.")
        api.speak(f"Should I open {_VIDEO_URL}?")
        for text in api.tts.said("say"):
            assert "\\" not in text and "http" not in text and "Users" not in text
    api, _ = _narr_api(monkeypatch, "normal")
    api._reset_narration()
    assert api.speak_narration(f"Navigating to {_VIDEO_URL}", major=True) == \
        "Navigating to Youtube"
    api, _ = _narr_api(monkeypatch, "full")    # Full: word for word, but no raw link
    api.speak(f"Should I open {_VIDEO_URL}?")
    assert api.tts.said("say") == ["Should I open a link?"]


def test_normal_rate_limits_narration_and_never_repeats_a_step():
    gate = NarrationGate()
    assert gate.decide("Opening Notepad", "normal", 0.0)[1] == "said"
    assert gate.decide("Typing the list", "normal", 3.0) == ("", "rate")
    assert gate.decide("Typing the list", "normal", NARRATION_GAP_S + 0.1)[1] == "said"
    assert gate.decide("Opening Notepad", "normal", 60.0) == ("", "repeat")
    assert gate.decide("Still working.", "normal", 80.0, key="heartbeat 1")[1] == "said"
    assert gate.decide("Still working.", "normal", 100.0, key="heartbeat 2")[1] == "said"
    assert gate.decide("Battery 80%", "normal", 200.0, major=False) == ("", "minor")
    long_line = "Navigating to the page about " + " ".join(["word"] * 20)
    assert len(gate.decide(long_line, "normal", 300.0)[0].split()) <= tts_mod.NARRATION_MAX_WORDS


def test_quiet_and_brief_never_start_the_heartbeat(monkeypatch):
    for level, expect in (("quiet", None), ("brief", None)):
        api, _ = _narr_api(monkeypatch, level)
        assert api._start_heartbeat(gen=1) is None


def test_the_answer_and_a_question_cut_narration_first(monkeypatch):
    api, _ = _narr_api(monkeypatch, "full")
    api._reset_narration()
    api.speak_narration("Navigating to the results page", major=True)
    api.speak_answer("Done.")
    api.speak("Which one?")
    assert api.tts.events == [("narr", "Navigating to the results page"), ("cut",),
                              ("say", "Done."), ("cut",), ("say", "Which one?")]


def _bare_engine(monkeypatch):
    from queue import Queue

    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._q, t._cv, t._outstanding, t.finished_at = Queue(), threading.Condition(), 0, None
    t._generation, t._seq, t._narration_cut_seq, t._current_narration = 0, 0, 0, False
    t._sounddevice_playing, t._engine, t._fallback_speaking = threading.Event(), None, False
    stops = []
    monkeypatch.setattr(tts_mod, "sd", SimpleNamespace(stop=lambda **_k: stops.append(1)))
    return t, stops


def test_cut_narration_drops_queued_narration_and_keeps_the_rest(monkeypatch):
    t, stops = _bare_engine(monkeypatch)
    t.say_narration("Navigating to the page")
    t.say("Which one?")
    t.say_narration("Still working.")
    assert t._outstanding == 3
    assert t.cut_narration() == 2
    assert list(t._q.queue) == [(0, "Which one?")] and t._outstanding == 1
    assert stops == []                                     # nothing was playing


def test_cut_narration_stops_the_narration_now_playing_only(monkeypatch):
    t, stops = _bare_engine(monkeypatch)
    t.say("Earlier answer")
    t._current_narration = True                            # narration is being spoken
    t._sounddevice_playing.set()
    pb = t._playback = tts_mod._Playback([0.0, 0.0], 1000)  # its owned stream
    assert t.cut_narration() == 1
    assert t._generation == 1 and list(t._q.queue) == [(1, "Earlier answer")]  # re-stamped
    # Only a signal: the TTS thread aborts and closes; never sounddevice's stop().
    assert pb.cut and pb.wake.is_set() and stops == []


def test_the_worker_skips_narration_cut_while_it_was_being_dequeued(monkeypatch):
    t, _ = _bare_engine(monkeypatch)
    spoken = []
    t._speak_one = lambda gen, text: spoken.append(text)
    t.say_narration("Navigating to the page")
    t.say("The answer.")
    with t._cv:
        t._narration_cut_seq = t._seq      # cut after the worker took it off the queue
    threading.Thread(target=t._worker, daemon=True).start()
    t._q.join()
    assert spoken == ["The answer."] and not t.speaking


def test_questions_errors_and_the_greeting_speak_at_every_level(monkeypatch):
    for level in ("quiet", "brief", "normal", "full"):
        api, _ = _narr_api(monkeypatch, level)
        api.speak("Should I send it?")                         # confirmation
        api.speak("What should the file be called?")           # ask_user
        api.speak("I couldn't reach the model service.")      # error
        api.speak("Welcome home. You were in MistAI.")         # Welcome home greeting
        assert len(api.tts.said("say")) == 4, level


# ============================================================
# PAGE UPDATES AND PUSH-TO-TALK HANDOFF MARKS
# ============================================================

# A push-to-talk press from the Talk shortcut logged router_done 12.2 s after
# stt_done while the router call took 2.95 s: the turn waited on
# evaluate_js (the shared WinForms UI thread) for its page updates. Page
# updates now go through one ordered sender thread; the caller waits at most
# Api.NOTIFY_WAIT_S. Each handoff of the turn is a [VoiceTiming] mark.

from core.api import js_label  # noqa: E402


class _SlowWindow:
    """evaluate_js blocks until released, like a busy UI thread."""

    def __init__(self):
        self.calls, self.release = [], threading.Event()

    def evaluate_js(self, js):
        self.release.wait(5)
        self.calls.append(js)


def _page_api(monkeypatch, window):
    api = Api.__new__(Api)
    api._window = window
    monkeypatch.setattr(Api, "NOTIFY_WAIT_S", 0.05)
    monkeypatch.setattr(Api, "NOTIFY_SLOW_S", 0.1)
    return api


def test_a_busy_page_never_holds_the_caller(monkeypatch, capsys):
    window = _SlowWindow()
    api = _page_api(monkeypatch, window)
    t0 = time.monotonic()
    api._notify_js(f'handleListenState("idle","{esc(HEARD)}")')
    api._notify_js(f'handleVoiceTurn("{esc(HEARD)}")')
    assert time.monotonic() - t0 < 1.0                     # not the UI thread's wait
    out = capsys.readouterr().out
    assert "[UI] page busy: not waiting for handleListenState (over 0.05s)" in out
    assert out.count("[UI] page busy") == 1                # rate-limited
    window.release.set()
    deadline = time.monotonic() + 3
    while len(window.calls) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    # Delivered, in order, exactly as sent.
    assert window.calls == [f'handleListenState("idle","{esc(HEARD)}")',
                            f'handleVoiceTurn("{esc(HEARD)}")']
    time.sleep(0.05)
    out = capsys.readouterr().out
    assert "[UI] page update took" in out and "(handleListenState)" in out
    assert not any(w in out for w in VOICE_TURNS_SECRET_WORDS)


def test_a_quick_page_is_waited_for_and_logs_nothing(monkeypatch, capsys):
    window = SimpleNamespace(calls=[])
    window.evaluate_js = window.calls.append
    api = _page_api(monkeypatch, window)
    monkeypatch.setattr(Api, "NOTIFY_WAIT_S", 2.0)
    for i in range(5):
        api._notify_js(f"handleStep({i})")
    assert window.calls == [f"handleStep({i})" for i in range(5)]   # each done on return
    assert "[UI]" not in capsys.readouterr().out


def test_no_window_sends_nothing_and_starts_no_thread():
    api = Api.__new__(Api)
    api._window = None
    api._notify_js("handleListenState('idle','')")
    assert "_js_queue" not in api.__dict__


def test_a_failing_page_update_never_raises(monkeypatch):
    def boom(js):
        raise RuntimeError("page gone")

    api = _page_api(monkeypatch, SimpleNamespace(evaluate_js=boom))
    api._notify_js("handleListenState('idle','')")
    api._notify_js("handleListenState('idle','')")


@pytest.mark.parametrize("js, label", [
    ('handleListenState("idle","open my banking password")', "handleListenState"),
    ("  showPttNote('x')", "showPttNote"),
    ("window.foo.bar(1)", "window.foo.bar"),
    ("1+1", "script"),
    ("", "script"),
])
def test_js_label_names_the_function_only(js, label):
    assert js_label(js) == label


def test_ptt_turn_marks_every_handoff_from_the_press(monkeypatch):
    lines = []
    api = _ptt_api(monkeypatch, heard="open my banking password")
    api.voice_timer = VoiceTimer(log=lines.append)

    def ask(message, gender=None, input_mode="text", model=None):
        api._voice_mark("router_start")                   # ask_mistai's mark (voice mode)
        return _ok()

    api.ask_mistai = ask
    api.push_to_talk()
    names = [re.match(r"\[VoiceTiming\] ptt: (\S+) \+", l).group(1) for l in lines]
    assert names[:2] == ["turn_thread", "page_waiting"]   # timer started at the press
    order = ["stt_done", "page_idle", "profile_read", "turn_shown", "router_start"]
    assert [n for n in names if n in order] == order
    # The heard words never reach a mark ("open" is also in the mark mic_open).
    assert not any(w in l for l in lines for w in VOICE_TIMING_SECRET_WORDS if w != "open")


def test_the_press_time_is_the_turns_start(monkeypatch):
    class Clock:
        t = 100.0

        def __call__(self):
            return self.t

    clock = Clock()
    lines = []
    api = _ptt_api(monkeypatch, heard=None)
    api.voice_timer = VoiceTimer(clock=clock, log=lines.append)
    real_turn = Api._ptt_turn

    def delayed_turn(self):
        clock.t += 1.5                                     # the thread starts late
        return real_turn(self)

    monkeypatch.setattr(Api, "_ptt_turn", delayed_turn)
    api.push_to_talk()
    assert lines[0] == "[VoiceTiming] ptt: turn_thread +1.50s (total 1.50s)"


# ============================================================
# INPUT CLIPPING
# ============================================================

# Peaks at full scale on claps and listen clips: counted (numbers only), one
# log line when clipping starts and stops, and a one-line hint under
# Settings > Voice & Listening.

from core import greeting as greeting_mod  # noqa: E402


def test_peak_dbfs_maps_samples_to_dbfs():
    assert greeting_mod.peak_dbfs(32767) == pytest.approx(0.0, abs=0.001)
    assert greeting_mod.peak_dbfs(16384) == pytest.approx(-6.02, abs=0.01)
    assert greeting_mod.peak_dbfs(None) is None


def test_clip_watch_needs_repeated_full_scale_peaks():
    w = greeting_mod.ClipWatch()
    assert (w.window, w.repeat, w.limit_db) == (10, 3, -0.1)
    assert w.note(-0.05, "clap") == "" and w.note(0.0, "clip") == ""    # two: not yet
    assert w.note(-12.0, "clip") == ""
    assert w.note(-0.0, "clap") == "on" and w.clipping                  # the third
    assert w.note(-0.0, "clap") == ""
    assert w.counts() == (4, 5, {"clap": 3, "clip": 1})
    for _ in range(8):                                                  # quiet peaks push them out
        w.note(-20.0, "clip")
    assert not w.clipping
    assert w.note(None) == ""                                           # unknown peak: ignored


def test_clip_watch_ends_when_fewer_than_repeat_remain():
    w = greeting_mod.ClipWatch(window=4, repeat=2)
    w.note(0.0)
    assert w.note(0.0) == "on"
    changes = [w.note(-30.0) for _ in range(3)]
    assert changes == ["", "", "off"]


def _clip_api():
    api = Api.__new__(Api)
    return api


def test_repeated_clipping_logs_counts_only_and_shows_the_hint(capsys):
    api = _clip_api()
    assert api.get_input_clipping() == {"clipping": False, "hint": ""}
    api._on_clap = Api._on_clap.__get__(api)
    api._welcome_trigger = lambda *a, **k: False
    for _ in range(2):
        api._on_clap({"peak_db": -0.0, "gap": 0.3})
    api._note_audio_peak(sr.AudioData(struct.pack("<h", 32767) * 800, 16000, 2), "clip")
    out = capsys.readouterr().out
    assert ("[Mic] input clipping detected: 3 of the last 3 peaks at full scale "
            "(session: clap 2, clip 1)") in out
    assert api.get_input_clipping() == {"clipping": True, "hint": greeting_mod.CLIP_HINT}
    assert greeting_mod.CLIP_HINT == "Input is clipping, move the mic away or lower input volume."
    for _ in range(10):
        api._note_audio_peak(sr.AudioData(struct.pack("<h", 3000) * 800, 16000, 2))
    assert "[Mic] input clipping stopped: 2 of the last 10 peaks" in capsys.readouterr().out
    assert api.get_input_clipping()["hint"] == ""


def _clip_note_api():
    api = _clip_api()
    api.notes = []
    api._notify_js = lambda js: api.notes.append(js)
    return api


def test_clipping_shows_one_chat_note_per_session(capsys):
    api = _clip_note_api()
    for _ in range(3):
        api._note_input_peak(-0.0, "clip")
    assert api.notes == [f'handleSystemNote("{greeting_mod.CLIP_CHAT_NOTE}")']
    assert "Windows" in greeting_mod.CLIP_CHAT_NOTE and "input volume" in greeting_mod.CLIP_CHAT_NOTE
    # Stops, starts again: the log says so, the chat note is not repeated.
    for _ in range(10):
        api._note_input_peak(-30.0, "clip")
    for _ in range(3):
        api._note_input_peak(-0.0, "clap")
    assert api._clip_watch().clipping and len(api.notes) == 1
    out = capsys.readouterr().out
    assert out.count("[Mic] input clipping detected") == 2
    assert out.count("[Mic] clipping note shown in chat") == 1
    assert api.get_input_clipping()["hint"] == greeting_mod.CLIP_HINT    # Settings hint kept


def test_no_clipping_note_when_the_input_is_fine():
    api = _clip_note_api()
    for _ in range(12):
        api._note_input_peak(-6.0, "clip")
    api._note_input_peak(-0.0, "clip")                       # one loud peak is not clipping
    api._note_input_peak(-0.0, "clip")
    assert api.notes == [] and not api._clip_watch().clipping


def test_the_clipping_note_is_never_spoken():
    api = _clip_note_api()
    spoken = []
    api.speak = lambda *a, **k: spoken.append(a)
    api.speak_answer = lambda *a, **k: spoken.append(a)
    api.speak_narration = lambda *a, **k: spoken.append(a)
    for _ in range(3):
        api._note_input_peak(0.0, "clip")
    assert len(api.notes) == 1 and spoken == []


def test_a_bad_clip_never_raises():
    api = _clip_api()
    api._note_audio_peak(object())
    api._note_input_peak("loud", "clip")
    assert api.get_input_clipping()["clipping"] is False


def test_the_listen_notes_its_clip_peak(monkeypatch):
    lines = []
    api, _ = _listen_api(lines, lambda: "ok")
    noted = []
    api._note_audio_peak = lambda audio, source="clip": noted.append(source)

    class Rec(type(api.recognizer)):
        def listen(self, src, timeout=None, phrase_time_limit=None):
            return sr.AudioData(b"\x00\x00" * 160, 16000, 2)

    api.recognizer = Rec()
    api.voice_timer.start("followup")
    assert api._listen_once(timeout=5) == "ok"
    assert noted == ["clip"]


def test_settings_shows_the_clip_hint_under_listening():
    # UI stage 2: the listening rows moved from Voice & Listening to Welcome Home.
    welcome = HTML.split('id="pane-welcome"', 1)[1].split("</section>", 1)[0]
    assert welcome.index('<h3 class="set-group">Listening</h3>') < welcome.index('id="clip-hint"')
    assert 'id="clip-hint"' in welcome and HTML.count('id="clip-hint"') == 1
    assert "runStep('clip',loadClipHint)" in HTML
    assert "pywebview.api.get_input_clipping()" in HTML


# ============================================================
# SPEECH SANITIZER TESTS
# ============================================================
# tts.clean_for_speech is the last step before any voice: symbols, code,
# links, paths and markup are never read aloud, plain sentences in any
# language pass unchanged, and every speech path goes through it.

import ast as _san_ast  # noqa: E402
import inspect  # noqa: E402
import random as _san_random  # noqa: E402
from pathlib import Path as _SanPath  # noqa: E402

from core.tts import NeuralTTS, clean_for_speech  # noqa: E402

_SAN_CASES = [
    # money
    ("$5.00", "5 dollars"),
    ("Costs $5.50 today.", "Costs 5 dollars and 50 cents today."),
    ("The total is $1,234.56.", "The total is 1,234 dollars and 56 cents."),
    ("$1 and $2.5 million", "1 dollar and 2.5 million dollars"),
    ("$5M budget", "5 million dollars budget"),
    ("\u00a31.01", "1 pound and 1 penny"),
    ("Price: 5 \u20ac", "Price: 5 euros"),
    # percent and connectors
    ("50% off", "50 percent off"),
    ("R&D", "R and D"),
    ("Tom &amp; Jerry", "Tom and Jerry"),
    ("#3 item", "number 3 item"),
    ("2 + 2 = 4", "2 plus 2 equals 4"),
    ("3 * 4", "3 times 4"),
    ("C# and F#", "C sharp and F sharp"),
    # links
    ("https://x.com/a?b=1 and https://y.org/c", "a link and"),
    ("Visit www.example.com/page.", "Visit a link."),
    ("![img](http://a/b.png) [docs](https://d.com/x)", "docs"),
    # paths
    ("C:\\Users\\me\\Documents\\report.pdf", "report"),
    ('Path: "C:\\Program Files\\App\\app.exe"', 'Path: "app"'),
    ("Saved to {desktop}\\notes.txt", "Saved to notes"),
    ("~/projects/mist/README.md", "README"),
    ("src/core/tts.py changed", "tts changed"),
    # code
    ("Run `npm i` now", "Run now"),
    ("```\nx=1\n```", ""),
    ("Here:\n```python\nprint('$x')\n```\nDone.", "Here: Done."),
    ("x = foo(bar); y = [1, 2]; z = {a: $b}", ""),
    ("Use --verbose flag", "Use verbose flag"),
    ("A -> B", "A B"),
    ("<b>bold</b> text", "bold text"),
    # shell / PowerShell variables
    ("$env:USERNAME is set", "is set"),
    ("Set $name to %APPDATA%", "Set to"),
    ("The value of ${HOME} is fine", "The value of is fine"),
    # emoji
    ("Hello \U0001F600 world \U0001F44D\U0001F3FD", "Hello world"),
    ("\U0001F468\u200d\U0001F469\u200d\U0001F467 family", "family"),
    ("Done \u2705", "Done"),
    # markdown and lists
    ("**Bold** _x_", "Bold x"),
    ("# Title", "Title."),
    ("- apples\n- pears", "apples. pears."),
    ("> quoted text", "quoted text"),
    ("| Name | Price |\n|---|---|\n| Tea | $3 |", "Name, Price. Tea, 3 dollars."),
    ("see [1] and [2]", "see and"),
    ("snake_case_name", "snake case name"),
    # hashes, ids, long numbers
    ("commit 9ebe9be done", "commit done"),
    ("id 123e4567-e89b-12d3-a456-426614174000", "id"),
    ("Call 5551234567 now", "Call now"),
    ("Token sk-abc123def456ghi789jkl012mno ok", "Token ok"),
    # lone symbols
    ("this\\that and a/b", "this that and a b"),
    ("@user hi", "user hi"),
    ("~5 minutes", "5 minutes"),
    # nothing speakable
    ("$", ""), ("***", ""), ("---", ""), ("   ", ""), ("", ""), (None, ""),
]

_SAN_UNCHANGED = [
    "I opened Notepad, typed your note, and saved it.",
    "Version 3.13.1 on 2026-12-14 at 10:30.",
    "e.g. this (see above).",
    'He said "hi" \u2014 then left\u2026',
    "It is 20\u00b0C.",
    "Caf\u00e9 cr\u00e8me \u00e0 Z\u00fcrich, na\u00efve r\u00e9sum\u00e9.",
    "\u041f\u0440\u0438\u0432\u0435\u0442, \u043a\u0430\u043a \u0434\u0435\u043b\u0430?",
    "\u6771\u4eac\u306f\u6674\u308c\u3067\u3059\u3002",
    "Bonjour !",
    "\u00bfD\u00f3nde est\u00e1? \u00a1Aqu\u00ed!",
    "\u0645\u0631\u062d\u0628\u0627 \u0628\u0627\u0644\u0639\u0627\u0644\u0645",
    "\u0928\u092e\u0938\u094d\u0924\u0947 \u0926\u0941\u0928\u093f\u092f\u093e",
    "Email me at a@b.com or call 555-123-4567.",
    "The score was 3/4 on 12/14/2026.",
    "A state-of-the-art approach.",
]

_SAN_SYMBOL_NAMES = re.compile(r"(?i)dollar ?sign|back ?slash|\bslash\b|asterisk|underscore|"
                               r"backtick|ampersand|percent sign|\bhash\b|\btilde\b|\bpipe\b")


@pytest.mark.parametrize("text, expected", _SAN_CASES)
def test_clean_for_speech_examples(text, expected):
    assert clean_for_speech(text) == expected


@pytest.mark.parametrize("text", _SAN_UNCHANGED)
def test_clean_for_speech_leaves_plain_sentences_alone(text):
    assert clean_for_speech(text) == text


def test_clean_for_speech_collapses_whitespace_only_in_plain_text():
    assert clean_for_speech("  Hello   there.\n\nHow are you?  ") == "Hello there. How are you?"


def test_clean_for_speech_says_a_link_once_per_message():
    out = clean_for_speech("Open https://a.com/x then https://b.com/y and https://c.com/z.")
    assert out.count("a link") == 1 and "http" not in out


def test_clean_for_speech_never_speaks_a_symbol_or_its_name():
    noisy = [text for text, _ in _SAN_CASES if text] + [
        "Total: $12.99 + tax = $14.03 (8% of #2) & more \\ / * _ ^ | ~ { } [ ] < > = $",
        "PS> Get-ChildItem $env:TEMP | Where {$_.Length -gt 1MB} > out.txt",
    ]
    for text in noisy:
        out = clean_for_speech(text)
        assert not set(out) & set("$\\*_#^`|~{}[]<>=+%&"), (text, out)
        assert not _SAN_SYMBOL_NAMES.search(out), (text, out)


def test_clean_for_speech_is_idempotent():
    rng = _san_random.Random(7)
    alphabet = list("ab1 .,$%&#*_/\\`~|{}[]<>=+-:;!?\"'()@\n") + ["\u00e9", "\U0001F600", "\u200d",
                                                                        "https://x.com/a ", "C:\\x\\y.txt "]
    samples = [t for t, _ in _SAN_CASES if t] + _SAN_UNCHANGED + [
        "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 80))) for _ in range(400)]
    for text in samples:
        once = clean_for_speech(text)
        assert clean_for_speech(once) == once, repr(text)


def test_clean_for_speech_is_fast_on_pathological_input():
    for text in ["$" * 200000, "`" * 100000, "[" * 50000 + "](" * 50000, "-" * 100000 + ">",
                 "a1" * 100000, "/a" * 100000, "\\a" * 100000, "http://" + "a." * 50000,
                 "\U0001F600\u200d" * 50000, "$(" * 50000, "#" * 100000, "1," * 100000, "x." * 100000]:
        t0 = time.perf_counter()
        clean_for_speech(text)
        assert time.perf_counter() - t0 < 1.0, repr(text[:8])


def _san_engine():
    eng = NeuralTTS.__new__(NeuralTTS)
    eng._cv = threading.Condition()
    eng._q = __import__("queue").Queue()
    eng._generation = eng._outstanding = eng._seq = 0
    return eng


def test_the_engine_cleans_every_line_for_both_voices():
    eng = _san_engine()
    eng.say("It costs $5.00 at https://shop.com/x")
    eng.say_narration("Reading C:\\Users\\me\\notes.txt")
    eng.say("`$env:PATH`")                                # nothing speakable: not queued
    queued = [item[1] for item in list(eng._q.queue)]
    assert queued == ["It costs 5 dollars at a link", "Reading notes"]
    assert eng._outstanding == 2


@pytest.mark.parametrize("level", ["brief", "normal", "full"])
def test_api_speech_and_subtitle_are_the_same_cleaned_line(monkeypatch, level):
    api, _ = _narr_api(monkeypatch, level)
    shown = []
    api._show_subtitle = shown.append
    api._reset_narration()
    api.speak("Delete **$HOME\\old**? It costs $5.00 (50%).")
    api.speak_narration("Searching for `rm -rf` & more", major=True)
    spoken = api.tts.said("say") + api.tts.said("narr")
    assert spoken and shown == spoken
    for line in spoken:
        assert clean_for_speech(line) == line
        assert not set(line) & set("$*`%&\\")


def test_api_speak_says_nothing_when_nothing_is_speakable(monkeypatch):
    api, _ = _narr_api(monkeypatch, "full")
    shown = []
    api._show_subtitle = shown.append
    api.speak("```\nx = 1\n```")
    assert api.tts.said("say") == [] and shown == []


_SAN_ROOT = _SanPath(__file__).resolve().parent.parent
# (file, function) pairs allowed to hand text to a voice engine directly.
_SAN_ENGINE_CALLERS = {("core/tts.py", "_synth"), ("core/tts.py", "_fallback"),
                       ("core/api.py", "speak"), ("core/api.py", "speak_narration"),
                       # the crash soak calls NeuralTTS.say/say_narration, which clean
                       ("tools/soak_tts_streams.py", "speaker"),
                       ("tools/soak_tts_streams.py", "confirmer")}
_SAN_ENGINE_ATTRS = {"say", "say_narration", "runAndWait", "Communicate", "speak_text"}


def _san_engine_calls(path):
    """(function name, what) for every voice-engine call in one file: a
    method call named like an engine's (say, say_narration, runAndWait,
    Communicate), a getattr that fetches one, and a bare-name call in a
    function that did such a getattr (say = getattr(tts, "say_narration"))."""
    tree = _san_ast.parse(path.read_text(encoding="utf-8"))
    found, bare, fetched = [], [], set()

    def walk(node, fn):
        for child in _san_ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (_san_ast.FunctionDef,
                                                    _san_ast.AsyncFunctionDef)) else fn
            if isinstance(child, _san_ast.Call):
                f = child.func
                if isinstance(f, _san_ast.Attribute) and f.attr in _SAN_ENGINE_ATTRS:
                    found.append((fn, f.attr))
                elif isinstance(f, _san_ast.Name) and f.id == "getattr":
                    if any(isinstance(a, _san_ast.Constant) and a.value in _SAN_ENGINE_ATTRS
                           for a in child.args):
                        found.append((fn, "getattr"))
                        fetched.add(fn)
                elif isinstance(f, _san_ast.Name):
                    bare.append((fn, f.id))
            walk(child, name)
    walk(tree, "")
    return found + [(fn, what) for fn, what in bare if fn in fetched]


def test_no_voice_call_can_skip_the_sanitizer():
    files = [p for d in ("core", "ui", "tools") for p in (_SAN_ROOT / d).rglob("*.py")]
    files.append(_SAN_ROOT / "assistant.py")
    bad = []
    for path in files:
        rel = path.relative_to(_SAN_ROOT).as_posix()
        for fn, what in _san_engine_calls(path):
            if (rel, fn) not in _SAN_ENGINE_CALLERS:
                bad.append(f"{rel}:{fn} {what}")
    assert bad == []
    # The four doors clean first: the engine's queue entries and Api's speech.
    assert "clean_for_speech(text)" in inspect.getsource(NeuralTTS.say)
    assert "clean_for_speech(text)" in inspect.getsource(NeuralTTS.say_narration)
    assert "_clean_spoken(" in inspect.getsource(Api.speak)
    assert "_clean_spoken(" in inspect.getsource(Api.speak_narration)
    assert "clean_for_speech(" in inspect.getsource(Api._clean_spoken)
    # Only say/say_narration put text on the engine's queue.
    src = (_SAN_ROOT / "core" / "tts.py").read_text(encoding="utf-8")
    assert src.count("self._q.put(") == 2


def test_the_sanitizer_never_touches_chat_or_answer_text():
    users = []
    for d in ("core", "ui"):
        for path in (_SAN_ROOT / d).rglob("*.py"):
            if "clean_for_speech" in path.read_text(encoding="utf-8"):
                users.append(path.relative_to(_SAN_ROOT).as_posix())
    # spoken.py builds only what is SAID for a confirmation, never the box.
    assert sorted(users) == ["core/api.py", "core/spoken.py", "core/tts.py"]
    api_src = (_SAN_ROOT / "core" / "api.py").read_text(encoding="utf-8")
    assert api_src.count("clean_for_speech(") == 1        # only inside _clean_spoken



# ============================================================
# SPEECH VERBOSITY TESTS
# ============================================================
# 2026-12-14 (speech-report.md Part B): one content-free count line per spoken
# line; no pointer padding on short answers; a headline of whole sentences
# when the answer is on screen; caps by kind (confirmations and questions are
# never cut); a typed request's answer is shown silently unless Settings >
# Assistant "Speak answers to typed requests" is on; Normal skips the
# narration of fast steps.

from core.planner import _say_answer as _verb_say_answer  # noqa: E402
from core.tts import (HEADLINE_FIRST_SLACK, KIND_WORD_CAP, NARRATION_FAST_STEP_S,  # noqa: E402
                      POINTER_ANSWER, POINTER_MIN_ANSWER_WORDS, REPLY_SENTENCE_CAP,
                      REPLY_WORD_CAP, SPEECH_KINDS, cap_for_kind, clean_for_speech,
                      spoken_answer_parts, whole_sentences)

_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
             "ninth", "tenth")
_TEN = [f"The {w} sentence holds eight words in total." for w in _ORDINALS]


class _VerbMemory:
    """A user_profile stand-in: rows in a dict."""

    def __init__(self, level="brief", rows=None):
        self.rows = {"speech_level": level, **(rows or {})}

    def get_profile(self, key, default=None):
        return self.rows.get(key, default)

    def set_profile(self, key, value):
        self.rows[key] = value


def _verb_api(level="brief", rows=None):
    api = Api.__new__(Api)
    api.memory = _VerbMemory(level, rows)
    api.tts = _NarrTTS()
    return api


@pytest.mark.parametrize("level, count", [("quiet", 0), ("brief", 1), ("normal", 2),
                                          ("full", 4)])
def test_a_long_answer_becomes_a_headline_of_whole_sentences(level, count):
    said = spoken_answer(" ".join(_TEN), level)
    assert said == " ".join(_TEN[:count])
    assert len(said.split()) <= REPLY_WORD_CAP[level]
    assert count == min(REPLY_SENTENCE_CAP[level], REPLY_WORD_CAP[level] // 8)


@pytest.mark.parametrize("level", ["brief", "normal", "full"])
def test_short_answers_within_the_cap_are_said_whole(level):
    short = "Done. I saved the file. It is in your Documents folder."     # 11 words
    assert spoken_answer(short, level) == short
    # Within the word cap, the sentence cap does not apply: all four said.
    four = " ".join(_TEN[:3]) + " Done."                              # 25 words
    if REPLY_WORD_CAP[level] >= 25:
        assert spoken_answer(four, level) == four


def test_a_headline_never_cuts_mid_sentence_or_mid_word():
    pool = _TEN + ["Short one.", "This sentence is a good deal longer than the others are, "
                   "with a clause or two and then some more words at the end."]
    for level in ("brief", "normal", "full"):
        for start in range(len(pool)):
            text = " ".join(pool[start:] + pool[:start])
            said = spoken_answer(text, level)
            whole = {tts_mod._close(s) for s, _ in tts_mod._sentences(text)}
            parts = [p for p in tts_mod._SENTENCE_END_RX.split(said) if p]
            assert parts, (level, start)
            for part in parts:
                assert part in whole or part == POINTER_ANSWER, (level, part)


def test_a_first_sentence_far_over_the_cap_is_replaced_by_the_pointer():
    long_one = " ".join(["word"] * int(REPLY_WORD_CAP["brief"] * HEADLINE_FIRST_SLACK + 1)) + "."
    assert spoken_answer(long_one + " Then a short one.", "brief") == POINTER_ANSWER
    within = " ".join(["word"] * (REPLY_WORD_CAP["brief"] + 3)) + "."
    assert spoken_answer(within + " Then a short one.", "brief") == within   # said whole


def test_a_headline_skips_lists_code_and_long_numbers():
    answer = ("Your order 55512345 was paid in full yesterday evening.\n"
              "```powershell\nGet-ChildItem -Path C:\\temp\n```\n"
              "- notes.txt\n- plan.docx\n"
              "The parcel left the depot this morning.")
    said = spoken_answer(answer, "brief")
    assert said == "The parcel left the depot this morning. " + POINTER_LIST
    for text, kind in (("It is 42 degrees.", "text"), ("Your 2 files are 3 MB.", "text"),
                       ("The scores were 3, 5, 8 and 13.", "number"),
                       ("Call 5551234567 now.", "number")):
        assert tts_mod._headline_kind(text, "text") == kind, text
    code = tts_mod._code_bits("Run `ls -la` first. Then the tools list.")
    assert tts_mod._headline_kind("Run ls -la first.", "text", code) == "code"
    assert tts_mod._headline_kind("Then the tools list.", "text", code) == "text"


def test_the_pointer_never_pads_a_short_answer():
    links = "\n1. https://a.example.com\n2. https://b.example.com"
    said, _, pointer = spoken_answer_parts("Found it." + links, "brief")
    assert (said, pointer) == ("Found it.", "")                   # 6 words: no padding
    long_lead = "Here are the three weather pages I found for you today."
    said, _, pointer = spoken_answer_parts(long_lead + links, "brief")
    assert pointer == POINTER_LINKS and said == long_lead + " " + POINTER_LINKS
    # The answer already says its content is on screen: no second pointer.
    told = "I put the two weather pages on screen for you to pick from."
    said, _, pointer = spoken_answer_parts(told + links, "brief")
    assert pointer == "" and said == told
    # Nothing else would be said: the pointer is the whole line.
    assert spoken_answer("https://a.example.com/x", "brief") == POINTER_LINKS
    # Never more words than a short answer unless nothing else is said.
    for text in ("Done.", "Saved it.\n- a.txt", "Opened it.\nC:\\x\\y.txt",
                 "Found 2 pages.\nhttps://a.example.com"):
        assert len(text.split()) < POINTER_MIN_ANSWER_WORDS
        said = spoken_answer(text, "brief")
        assert len(said.split()) <= len(text.split()), text


@pytest.mark.parametrize("level", ["quiet", "brief", "normal", "full"])
def test_confirmations_and_questions_are_never_cut(level):
    confirm = ("Should I run this command? It deletes the 42 temporary files in your "
               "Downloads folder that are older than thirty days, including the two "
               "large installers. Nothing else is touched, and the Recycle Bin is not "
               "used, so they cannot be restored afterwards. Say yes to go ahead or no "
               "to stop here.")
    assert 250 <= len(confirm) <= 300
    api = _verb_api(level)
    for kind in ("confirmation", "question", "other"):
        api.speak(confirm, kind=kind)
    said = api.tts.said("say")
    assert said[0] == said[1] == said[2]
    assert len(said[0].split()) > max(c[level] for c in KIND_WORD_CAP.values())
    assert "confirmation" not in KIND_WORD_CAP and "question" not in KIND_WORD_CAP


@pytest.mark.parametrize("kind", ["error", "alert", "welcome-home"])
@pytest.mark.parametrize("level", ["quiet", "brief", "normal", "full"])
def test_errors_alerts_and_welcome_home_are_capped_by_whole_sentences(kind, level):
    line = " ".join(_TEN)
    api = _verb_api(level)
    api.speak(line, kind=kind)
    said = api.tts.said("say")[0]
    cap = KIND_WORD_CAP[kind][level]
    assert said == " ".join(_TEN[:cap // 8]) and len(said.split()) <= cap
    # The first sentence is always said whole, even over the cap.
    huge = " ".join(["word"] * (cap + 10)) + ". Next."
    assert cap_for_kind(huge, kind, level) == " ".join(["word"] * (cap + 10)) + "."


@pytest.mark.parametrize("kind", ["reminder", "briefing", "research-ready", "job"])
def test_reminders_briefing_and_research_keep_their_own_form(kind):
    line = " ".join(_TEN)
    api = _verb_api("brief")
    api.speak(line, kind=kind)
    assert api.tts.said("say") == [line]


def test_whole_sentences_trims_only_at_sentence_ends():
    text = "One two three. Four five six seven. Eight nine ten eleven twelve."
    assert whole_sentences(text, 8) == "One two three. Four five six seven."
    assert whole_sentences(text, 2) == "One two three."
    assert whole_sentences(text, 99) == text
    assert whole_sentences("", 5) == ""


def test_every_spoken_line_logs_its_kind_level_and_word_count_only(capsys):
    api = _verb_api("brief")
    api.speak("Should I delete the old backups now?", kind="confirmation")
    api.speak(" ".join(_TEN), kind="error")
    api.speak_answer("The weather is sunny and warm today.")
    out = capsys.readouterr().out
    assert "[Speech] queued confirmation at brief: 7 words\n" in out
    assert f"[Speech] queued error at brief: 16 words (capped from 80)\n" in out
    assert "[Speech] queued reply at brief: 7 words\n" in out
    assert "backups" not in out and "weather" not in out and "sentence" not in out
    api = _verb_api("normal")
    api._reset_narration()
    api.speak_narration("Searching for lofi beats", major=True)
    out = capsys.readouterr().out
    assert "[Speech] queued narration at normal: 4 words\n" in out and "lofi" not in out
    assert set(SPEECH_KINDS) >= {"reply", "narration", "question", "confirmation", "error",
                                 "alert", "welcome-home", "briefing", "reminder",
                                 "research-ready"}


def test_every_speech_call_site_names_its_kind():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "core"
    untagged = []
    for name in ("agent.py", "api.py", "planner.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "speak"):
                untagged.append(f"{name}:{node.lineno}")          # a bare .speak(...) call
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "call_speech" and isinstance(node.args[0], ast.Attribute)
                    and node.args[0].attr == "speak"
                    and not any(k.arg == "kind" for k in node.keywords)):
                untagged.append(f"{name}:{node.lineno}")
    assert untagged == []


def test_typed_requests_answer_silently_unless_the_setting_is_on(capsys):
    from core.agent import AgentLoop

    api = _verb_api("brief")
    answer = "The weather is sunny and warm today."
    assert api.speak_answer(answer, input_mode="text") == ""
    assert api.tts.said("say") == []
    assert "[Speech] brief: said 0 of 7 words (typed request)" in capsys.readouterr().out
    assert api.speak_answer(answer, input_mode="voice") == answer
    assert api.speak_answer(answer) == answer                       # a notice: no request
    AgentLoop._speak_done(SimpleNamespace(api=api), answer, answer, "", input_mode="text")
    _verb_say_answer(api, "Completed all 3 phases of Report.", "text")
    assert api.tts.said("say") == [answer, answer]
    AgentLoop._speak_done(SimpleNamespace(api=api), answer, answer, "", input_mode="voice")
    assert api.tts.said("say") == [answer] * 3
    # Errors and questions for a typed request still speak (speak(), not answers).
    api.speak("I couldn't reach the model service.", kind="error")
    api.speak("Which file should I open?", kind="question")
    assert len(api.tts.said("say")) == 5
    assert api.speak_answer("Typed failure summary.", kind="error", input_mode="text")
    # The setting on: typed answers are said too.
    api.set_speak_typed_answers(True)
    assert api.speak_answer(answer, input_mode="text") == answer
    assert api_mod.answer_speaks(api, "text") is True
    assert api_mod.answer_speaks(SimpleNamespace(), "text") is False
    assert api_mod.answer_speaks(SimpleNamespace(), "voice") is True


def test_typed_chat_replies_follow_the_same_setting():
    api = _verb_api("brief")
    api.memory.add_conversation = lambda *_a: None
    api._note_last_result = lambda *_a, **_k: None
    api._screenq_reply("what is on screen", "A login page.", "text")
    assert api.tts.said("say") == []
    api.memory.rows["speak_typed_answers"] = "1"
    api._screenq_reply("what is on screen", "A login page.", "text")
    assert api.tts.said("say") == ["A login page."]


def test_speak_typed_answers_setting_persists_and_defaults_off():
    api = _verb_api()
    assert api.get_speak_typed_answers() == {"on": False}
    r = api.set_speak_typed_answers(True)
    assert r == {"success": True, "on": True} and api.memory.rows["speak_typed_answers"] == "1"
    again = Api.__new__(Api)                       # a relaunch reads the same row
    again.memory = api.memory
    assert again.get_speak_typed_answers() == {"on": True}
    assert api.set_speak_typed_answers(False)["on"] is False
    assert api.memory.rows["speak_typed_answers"] == "0"

    def broken(*_a):
        raise OSError("disk")
    api.memory.set_profile = broken
    bad = api.set_speak_typed_answers(True)
    assert bad["success"] is False and bad["on"] is False
    assert Api.__new__(Api).get_speak_typed_answers() == {"on": False}     # no database


def test_the_settings_page_has_the_typed_answers_switch():
    assert HTML.count('id="sw-typed-speech"') == 1
    # UI stage 2: moved from Assistant to Speech, beside "How much Mist speaks".
    speech = HTML.split('id="pane-speech"', 1)[1].split("</section>", 1)[0]
    assert speech.index('id="sel-speech"') < speech.index('id="sw-typed-speech"')
    assert "['sw-typed-speech','Speak answers to typed requests']" in HTML
    assert "runStep('typedspeech',loadTypedSpeech)" in HTML
    assert "pywebview.api.set_speak_typed_answers(" in HTML


class _HeldTimer:
    """threading.Timer stand-in: started, cancelled and fired by hand."""
    made = []

    def __init__(self, delay, fn):
        self.delay, self.fn = delay, fn
        self.daemon = False
        self.started = self.cancelled = False
        _HeldTimer.made.append(self)

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True


def test_normal_skips_the_narration_of_a_fast_step(monkeypatch, capsys):
    _HeldTimer.made = []
    monkeypatch.setattr(api_mod.threading, "Timer", _HeldTimer)
    api = _verb_api("normal")
    api._reset_narration()
    seq = api._narration_step_begin()
    assert api.speak_narration("Navigating to the results page", major=True) == ""
    held = _HeldTimer.made[-1]
    assert held.started and held.delay == NARRATION_FAST_STEP_S
    api._narration_step_end(seq)                       # the step ended first: fast
    assert held.cancelled and api.tts.said("narr") == []
    assert "[Narration] normal: not said (fast step)" in capsys.readouterr().out
    held.fn()                                          # a late tick says nothing
    assert api.tts.said("narr") == []
    # A slow step: still running when the timer fires, so the line is said.
    seq = api._narration_step_begin()
    api.speak_narration("Searching for lofi beats", major=True)
    _HeldTimer.made[-1].fn()
    api._narration_step_end(seq)
    assert api.tts.said("narr") == ["Searching for lofi beats"]
    assert "fast step" not in capsys.readouterr().out


def test_narration_outside_normal_or_outside_a_step_is_unchanged(monkeypatch):
    _HeldTimer.made = []
    monkeypatch.setattr(api_mod.threading, "Timer", _HeldTimer)
    for level, expect in (("quiet", []), ("brief", []),
                          ("full", ["Navigating to the results page"])):
        api = _verb_api(level)
        api._reset_narration()
        api._narration_step_begin()
        api.speak_narration("Navigating to the results page", major=True)
        assert api.tts.said("narr") == expect, level
    assert _HeldTimer.made == []
    api = _verb_api("normal")
    api._reset_narration()
    assert api.speak_narration("Opening Notepad", major=True) == "Opening Notepad"  # no step
    api._reset_narration()                             # a new task: no rate limit yet
    seq = api._narration_step_begin()
    assert api.speak_narration("Still working.", major=True, key="heartbeat 1",
                               step=False) == "Still working."     # the heartbeat
    assert api.speak_narration("On it.", major=True, start=True) == ""   # rate (said <8 s ago)
    api._narration_step_end(seq)
    assert _HeldTimer.made == []


def test_exec_sync_marks_each_action_for_narration():
    api = _verb_api("normal")
    seen = []
    api._track_selection = lambda _a: None
    api._act_hotkey = lambda _p: seen.append(api.__dict__.get("_narration_step")) or True
    assert Api._exec_sync(api, "hotkey", "ctrl+s") is True
    assert seen and seen[0] is not None
    assert api.__dict__.get("_narration_step") is None


# ============================================================
# VOICE PICKER
# ============================================================
# 2026-12-15 (voice-picker-report.md): Settings > Voice & Listening > Voice.
# The chosen edge-tts voice, rate and pitch reach the engine (clamped); an
# empty voice keeps the Gender mapping; a voice that is not available or that
# edge-tts refuses falls back to it; the list falls back to a built-in one
# offline; Preview goes through speak().

from core.tts import NeuralTTS, VoiceCatalog  # noqa: E402


# A NeuralTTS shell whose edge-tts records each Communicate call
def _picker_tts(monkeypatch, refuse=()):
    calls = []

    class NoAudioReceived(Exception):
        pass

    class _Comm:
        def __init__(self, text, voice, connect_timeout=None, **kw):
            calls.append(dict(kw, voice=voice))
            self.voice = voice

        async def stream(self):
            if self.voice in refuse:
                raise NoAudioReceived("no audio")
            yield {"type": "audio", "data": b"mp3"}

    monkeypatch.setattr(tts_mod, "edge_tts", SimpleNamespace(Communicate=_Comm), raising=False)
    monkeypatch.setattr(tts_mod, "sf", SimpleNamespace(read=lambda *_a, **_k: ([0.0], 1000)),
                        raising=False)
    monkeypatch.setattr(tts_mod, "sd", _strict_sd(on_start=lambda s: s.finish()))
    monkeypatch.setattr(tts_mod, "rms_envelope", lambda *_a: ())
    t = NeuralTTS.__new__(NeuralTTS)
    t._cv, t._generation, t._gender = threading.Condition(), 0, "none"
    t._sounddevice_playing = threading.Event()
    return t, calls


def test_rate_and_pitch_reach_edge_tts_clamped(monkeypatch):
    t, calls = _picker_tts(monkeypatch)
    t.set_voice("en-GB-OliverNeural", rate=-8, pitch=3)
    t._neural("hello", 0)
    assert calls[-1] == {"voice": "en-GB-OliverNeural", "rate": "-8%", "pitch": "+3Hz"}
    t.set_voice("en-GB-OliverNeural", rate=-99, pitch="+50Hz")       # clamped
    t._neural("hello", 0)
    assert calls[-1]["rate"] == "-30%" and calls[-1]["pitch"] == "+20Hz"
    t.set_voice("en-GB-OliverNeural", rate="fast", pitch=None)       # unreadable = 0
    assert t._prosody() == ("+0%", "+0Hz")


def test_default_settings_keep_the_old_edge_tts_call(monkeypatch):
    t, calls = _picker_tts(monkeypatch)
    t._neural("hello", 0)                         # never set: the Gender voice, no extras
    assert calls == [{"voice": config.EDGE_TTS_VOICE["none"]}]


def test_an_empty_voice_keeps_the_gender_mapping(monkeypatch):
    t, calls = _picker_tts(monkeypatch)
    t.set_gender("male")
    t.set_voice("", rate=5)
    t._neural("hello", 0)
    assert calls[-1]["voice"] == "en-US-GuyNeural" and calls[-1]["rate"] == "+5%"
    t.set_voice("not a voice name")                                  # bad shape: not used
    assert t._voice() == "en-US-GuyNeural"


def test_a_voice_edge_tts_refuses_falls_back_to_the_gender_voice(monkeypatch, capsys):
    t, calls = _picker_tts(monkeypatch, refuse=("en-XX-NobodyNeural",))
    t.set_voice("en-XX-NobodyNeural", rate=-8)
    t._neural("hello there", 0)
    assert [c["voice"] for c in calls] == ["en-XX-NobodyNeural", config.EDGE_TTS_VOICE["none"]]
    assert calls[-1]["rate"] == "-8%"                                # rate still applies
    out = capsys.readouterr().out
    assert "[TTS] chosen voice rejected (NoAudioReceived) -- using the Gender voice" in out
    assert "Nobody" not in out and "hello" not in out                # content-free
    t._neural("again", 0)                                            # no second try of it
    assert calls[-1]["voice"] == config.EDGE_TTS_VOICE["none"] and len(calls) == 3
    t.set_voice("en-XX-NobodyNeural")                                # a new choice: tried again
    assert t._voice() == "en-XX-NobodyNeural"


_RAW_VOICES = [
    {"ShortName": "en-GB-OliverNeural", "Gender": "Male", "Locale": "en-GB",
     "VoiceTag": {"VoicePersonalities": ["Friendly"]}},
    {"ShortName": "en-US-AvaNeural", "Gender": "Female", "Locale": "en-US", "VoiceTag": {}},
    {"ShortName": "de-DE-KatjaNeural", "Gender": "Female", "Locale": "de-DE"},
    {"ShortName": "", "Gender": "Male"},
]


def test_the_voice_list_is_fetched_once_and_english_only_by_default():
    fetched = []
    cat = VoiceCatalog(fetch=lambda: fetched.append(1) or _RAW_VOICES)
    voices, source = cat.voices()
    assert source == "online" and [v["name"] for v in voices] == [
        "en-GB-OliverNeural", "en-US-AvaNeural"]
    assert voices[0] == {"name": "en-GB-OliverNeural", "gender": "Male", "locale": "en-GB",
                         "tags": ["Friendly"]}
    every, _ = cat.voices(english_only=False)
    assert "de-DE-KatjaNeural" in [v["name"] for v in every]
    assert fetched == [1]                                            # cached
    assert cat.known("en-US-AvaNeural") is True and cat.known("en-GB-RyanNeural") is False


def test_offline_the_built_in_list_is_used_and_retried_later(capsys):
    tries = []

    def offline():
        tries.append(1)
        raise OSError("no network")

    cat = VoiceCatalog(fetch=offline)
    voices, source = cat.voices()
    names = [v["name"] for v in voices]
    assert source == "offline" and "en-GB-OliverNeural" in names
    assert all(n.startswith("en-") for n in names) and len(names) == len(config.FALLBACK_VOICES)
    assert "[Voice] voice list not fetched (OSError) -- built-in list" in capsys.readouterr().out
    cat.voices()
    assert tries == [1]                                              # not again at once
    assert cat.load(now=time.monotonic() + VoiceCatalog.RETRY_S + 1) == "offline"
    assert tries == [1, 1]
    # Offline, a well-formed voice outside the built-in list is not ruled out.
    assert cat.known("en-GB-OliverNeural") is True and cat.known("en-US-OtherNeural") is None


class _PickerTTS(_NarrTTS):
    def __init__(self):
        super().__init__()
        self.voice = None

    def set_voice(self, name="", rate=0, pitch=0):
        self.voice = (name, rate, pitch)


def _picker_api(rows=None, raw=_RAW_VOICES):
    api = _verb_api("brief", rows)
    api.tts = _PickerTTS()
    api._voice_catalog_obj = VoiceCatalog(fetch=lambda: raw)
    return api


def test_voice_settings_round_trip_and_apply_at_once():
    api = _picker_api()
    s = api.get_voice_settings()
    assert (s["voice"], s["rate"], s["pitch"], s["source"]) == ("", 0, 0, "online")
    assert s["limits"] == {"rate": [-30, 20], "pitch": [-20, 20]}
    r = api.set_voice_settings("en-GB-OliverNeural", -8, None)
    assert r["success"] and (r["voice"], r["rate"], r["pitch"]) == ("en-GB-OliverNeural", -8, 0)
    assert api.memory.rows["tts_voice"] == "en-GB-OliverNeural"
    assert api.memory.rows["tts_rate"] == "-8"
    assert api.tts.voice == ("en-GB-OliverNeural", -8, 0)            # the next line uses it
    r = api.set_voice_settings(None, 99, -99)                        # clamped, voice kept
    assert (r["voice"], r["rate"], r["pitch"]) == ("en-GB-OliverNeural", 20, -20)
    bad = api.set_voice_settings("Oliver; rm -rf", None, None)
    assert not bad["success"] and api.memory.rows["tts_voice"] == "en-GB-OliverNeural"
    r = api.reset_voice_settings()
    assert r["success"] and (r["voice"], r["rate"], r["pitch"]) == ("", 0, 0)
    assert api.tts.voice == ("", 0, 0)


def test_a_saved_voice_missing_from_the_list_uses_the_gender_voice(capsys):
    api = _picker_api({"tts_voice": "en-GB-RyanNeural", "tts_rate": "-8"})
    api._voice_catalog_obj.load()
    capsys.readouterr()
    assert api._apply_voice_settings() == ""
    assert api.tts.voice == ("", -8, 0)                              # rate kept
    out = capsys.readouterr().out
    assert "[Voice] saved voice not available -- using the Gender voice" in out
    assert "Ryan" not in out
    s = api.get_voice_settings()                                     # still shown, marked
    assert s["voice"] == "en-GB-RyanNeural" and s["voices"][0]["unavailable"] is True


def test_preview_speaks_through_the_normal_speech_path(capsys):
    api = _picker_api()
    spoken = []
    real = Api.speak
    api.speak = lambda text, interrupt=False, kind="other": (
        spoken.append((text, interrupt, kind)), real(api, text, interrupt=interrupt, kind=kind))
    assert api.preview_voice() == {"success": True}
    assert spoken == [(config.VOICE_PREVIEW_LINE, True, "other")]
    assert api.tts.said("say") == [config.VOICE_PREVIEW_LINE]
    out = capsys.readouterr().out
    assert "[Speech] queued other at brief:" in out and "[Voice] preview said" in out
    api._agent_lock = threading.Lock()
    api._agent_lock.acquire()
    assert not api.preview_voice()["success"]                        # never cuts a task
    assert len(spoken) == 1


def test_the_voice_picker_rows_sit_under_speech():
    # UI stage 2: the voice picker moved from Voice & Listening to Speech.
    modal = HTML.split('<div class="modal settings-modal" id="apiModal">', 1)[1]
    voice = modal[modal.index('id="pane-speech"'):modal.index('id="pane-screen"')]
    for el in ("voice-search", "voice-listbox", "voice-pop", "voice-count", "rng-voice-rate",
               "rng-voice-pitch", "btn-voice-preview", "btn-voice-reset", "voice-note"):
        assert HTML.count(f'id="{el}"') == 1 and voice.count(f'id="{el}"') == 1, el
    # The native select and the "All languages" box are gone: every language loads.
    for gone in ("sel-voice", "chk-voice-all", "chkVoiceAll", "selVoice", "All languages"):
        assert gone not in HTML, gone
    assert 'role="combobox"' in voice and 'aria-controls="voice-listbox"' in voice
    assert 'role="listbox"' in voice and 'for="voice-search"' in voice
    assert 'min="-30" max="20"' in voice and 'min="-20" max="20"' in voice
    js = _script()
    assert "runStep('voice',loadVoice)" in js
    assert "pywebview.api.get_voice_settings(true)" in js
    assert "innerHTML" not in _voice_picker_js()                     # text only
    assert "pywebview.api.set_voice_settings(fields.voice,fields.rate,fields.pitch)" in js
    assert "pywebview.api.preview_voice()" in js and "pywebview.api.reset_voice_settings()" in js
    assert {"get_voice_settings", "set_voice_settings", "reset_voice_settings",
            "preview_voice"} <= set(dir(Api))


# The page's voice picker script (VOICE PICKER section, up to TALK SHORTCUT)
def _voice_picker_js():
    js = _script()
    return js[js.index("// VOICE PICKER (Api.get_voice_settings"):js.index("// TALK SHORTCUT")]


# _popup_layers_js: the shared popup-layer helper (UI stage 2) the voice list
# registers with; its window pointerdown closes the list on an outside press
def _popup_layers_js():
    js = _script()
    return js[js.index("// POPUP LAYERS:"):js.index("// SETTINGS MODAL:")]


# Run a script in node and return its JSON output
def _node_json(tmp_path, code):
    import subprocess
    f = tmp_path / "voice.js"
    f.write_text(code, encoding="utf-8")
    out = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8",
                         timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_PICKER_VOICES = [
    {"name": "de-DE-ConradNeural", "gender": "Male", "locale": "de-DE", "tags": ["Friendly"]},
    {"name": "en-GB-OliverNeural", "gender": "Male", "locale": "en-GB", "tags": ["Positive"]},
    {"name": "en-GB-SoniaNeural", "gender": "Female", "locale": "en-GB", "tags": ["Positive"]},
    {"name": "en-IN-PrabhatNeural", "gender": "Male", "locale": "en-IN", "tags": ["Friendly"]},
    {"name": "en-US-AndrewMultilingualNeural", "gender": "Male", "locale": "en-US",
     "tags": ["Warm", "Confident", "Authentic", "Honest"]},
    {"name": "en-US-JennyNeural", "gender": "Female", "locale": "en-US", "tags": ["Considerate"]},
    {"name": "hi-IN-SwaraNeural", "gender": "Female", "locale": "hi-IN", "tags": ["Friendly"]},
    {"name": "zh-CN-XiaoxiaoNeural", "gender": "Female", "locale": "zh-CN", "tags": ["Warm"]},
]


@needs_node
def test_the_voice_filter_matches_name_gender_style_and_language(tmp_path):
    js = _script()
    block = js[js.index("// VOICE FILTER (pure"):js.index("// END VOICE FILTER")]
    queries = ["", "oliver", "OLI", "female", "male", "warm", "brit", "indian", "german",
               "multi male", "british female", "en-gb", "zzz", "  "]
    code = block + """
const voices = %s;
const NAMES = {'en-GB': ['British English', 'English (United Kingdom)'], 'en-IN': ['English (India)'],
  'en-US': ['American English'], 'de-DE': ['German (Germany)'], 'hi-IN': ['Hindi (India)'],
  'zh-CN': ['Chinese (China)']};
const names = (loc) => NAMES[loc] || [];
const short = (vs) => vs.map(v => v.name.split('-')[2].replace('Neural', ''));
const out = {};
for (const q of %s) out[q] = short(filterVoices(voices, q, names));
out['brit (no names)'] = short(filterVoices(voices, 'brit'));
console.log(JSON.stringify(out));
""" % (json.dumps(_PICKER_VOICES), json.dumps(queries))
    r = _node_json(tmp_path, code)
    # Empty: everything, English first, each group in the given order.
    assert r[""] == r["  "] == ["Oliver", "Sonia", "Prabhat", "AndrewMultilingual", "Jenny",
                                "Conrad", "Swara", "Xiaoxiao"]
    assert r["oliver"] == r["OLI"] == ["Oliver"]                        # name, any case
    assert r["female"] == ["Sonia", "Jenny", "Swara", "Xiaoxiao"]      # gender
    assert r["male"] == ["Oliver", "Prabhat", "AndrewMultilingual", "Conrad"]   # never "female"
    assert r["warm"] == ["AndrewMultilingual", "Xiaoxiao"]              # style tag, English first
    assert r["brit"] == ["Oliver", "Sonia"]                             # language name prefix
    assert r["indian"] == ["Prabhat", "Swara"]                          # "india" inside "indian"
    assert r["german"] == ["Conrad"]
    assert r["multi male"] == ["AndrewMultilingual"]                    # every word must match
    assert r["british female"] == ["Sonia"]
    assert r["en-gb"] == ["Oliver", "Sonia"]                            # locale
    assert r["zzz"] == []                                               # no matches
    assert r["brit (no names)"] == []                                   # names come from names()


# A tiny DOM for the voice picker script alone: elements by id, events, attributes
_PICKER_DOM = r"""
function mk(tag, id) {
  const e = {tag, id: id || '', children: [], dataset: {}, attrs: {}, value: '', title: '',
    className: '', handlers: {}, _t: '',
    classList: {s: new Set(), add(c) { this.s.add(c); }, remove(c) { this.s.delete(c); },
                contains(c) { return this.s.has(c); }},
    addEventListener(t, f) { (this.handlers[t] = this.handlers[t] || []).push(f); },
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k]; },
    appendChild(c) { c.parent = this; this.children.push(c); return c; },
    select() { this.selected = true; },
    contains(x) { for (let n = x; n; n = n.parent) if (n === this) return true; return false; },
    fire(t, ev) { for (const f of this.handlers[t] || []) f(ev); }};
  Object.defineProperty(e, 'textContent', {get() { return e._t; },
    set(v) { e._t = String(v); if (v === '') e.children = []; }});
  return e;
}
const els = {};
globalThis.document = {getElementById: (id) => els[id] || (els[id] = mk('div', id)),
                       createElement: (t) => mk(t)};
const winHandlers = {};
globalThis.window = globalThis;
window.addEventListener = (t, f) => { (winHandlers[t] = winHandlers[t] || []).push(f); };
const combo = document.getElementById('voice-combo'), pop = document.getElementById('voice-pop');
const box = document.getElementById('voice-search');
box.parent = combo; pop.parent = combo; document.getElementById('voice-listbox').parent = pop;
let ready = true;
const saved = [];
const VOICES = %VOICES%;
const state = (voice) => ({voice, rate: 0, pitch: 0, voices: VOICES, source: 'online',
  all_languages: true, limits: {rate: [-30, 20], pitch: [-20, 20]}});
globalThis.pywebview = {api: {
  get_voice_settings: async (all) => { saved.push(['get', all]); return state('en-US-AndrewMultilingualNeural'); },
  set_voice_settings: async (v, r, p) => { saved.push(['set', v, r, p]);
    return Object.assign(state(v === null ? 'en-US-AndrewMultilingualNeural' : v), {success: true, all_languages: false}); },
}};
"""


@needs_node
def test_the_voice_list_keyboard_and_mouse_handling(tmp_path):
    code = (_PICKER_DOM.replace("%VOICES%", json.dumps(_PICKER_VOICES)) + _popup_layers_js()
            + _voice_picker_js() + r"""
const tick = () => new Promise(r => setTimeout(r, 0));
const key = (k) => { const ev = {key: k, prevented: false, stopped: false,
  preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; }};
  box.fire('keydown', ev); return ev; };
const list = document.getElementById('voice-listbox');
const snap = () => ({open: pop.hidden === false, expanded: box.attrs['aria-expanded'],
  value: box.value, active: box.attrs['aria-activedescendant'],
  options: list.children.map(li => li.dataset.name || 'DEFAULT'),
  first: list.children.length ? list.children[0].children[0].textContent : '',
  current: list.children.filter(li => li.classList.contains('current')).map(li => li.dataset.name),
  selected: list.children.filter(li => li.attrs['aria-selected'] === 'true').map(li => li.id),
  count: document.getElementById('voice-count').textContent});
const type = (t) => { box.value = t; box.fire('input'); };
(async () => {
  const out = {};
  await loadVoice(); out.loaded = snap();
  out.downEv = key('ArrowDown').prevented; out.opened = snap();
  type('brit'); out.brit = snap();
  key('ArrowDown'); out.down1 = snap().active; key('ArrowDown'); out.down2 = snap().active;
  key('ArrowUp'); out.up = snap().active;
  const enter = key('Enter'); await tick(); out.enter = enter.prevented; out.picked = snap();
  const escClosed = key('Escape'); out.escClosed = escClosed.stopped;       // Settings may close
  key('ArrowDown'); type('jen');
  const esc = key('Escape'); out.esc = [esc.stopped, esc.prevented]; out.afterEsc = snap();
  key('ArrowDown'); type('zzz'); out.none = snap(); key('Enter'); await tick();
  const tab = key('Tab'); out.tab = [tab.prevented, snap().open];
  box.fire('click'); out.clickOpen = snap().open;
  for (const f of winHandlers['pointerdown']) f({target: box}); out.insideStays = snap().open;
  for (const f of winHandlers['pointerdown']) f({target: mk('div')}); out.outsideCloses = !snap().open;
  box.fire('click'); type('default'); out.def = snap();
  list.children[0].fire('click'); await tick(); out.defPicked = snap().value;
  out.saved = saved;
  console.log(JSON.stringify(out));
})();
""")
    r = _node_json(tmp_path, code)
    assert r["saved"][0] == ["get", True]                                # always every language
    assert not r["loaded"]["open"] and r["loaded"].get("expanded") is None
    assert r["loaded"]["value"].startswith("Andrew Multilingual · ")  # the chosen voice
    assert r["downEv"] is True
    o = r["opened"]
    assert o["open"] and o["expanded"] == "true"
    assert o["options"][0] == "DEFAULT" and o["first"] == 'Default (follows "Addresses you as")'
    assert o["options"][1:4] == ["en-GB-OliverNeural", "en-GB-SoniaNeural", "en-IN-PrabhatNeural"]
    assert o["current"] == ["en-US-AndrewMultilingualNeural"]
    assert o["active"] == "voice-opt-4" and o["selected"] == ["voice-opt-4"]   # the chosen one
    assert r["brit"]["options"] == ["en-GB-OliverNeural", "en-GB-SoniaNeural"]  # real Intl names
    assert r["brit"]["active"] == "voice-opt-0" and r["brit"]["count"] == "2 voices match."
    assert (r["down1"], r["down2"], r["up"]) == ("voice-opt-1", "voice-opt-1", "voice-opt-0")
    assert r["enter"] is True
    assert not r["picked"]["open"] and r["picked"]["value"].startswith("Oliver · ")
    assert ["set", "en-GB-OliverNeural", None, None] in r["saved"]
    assert r["escClosed"] is False                       # nothing open: Escape closes Settings
    assert r["esc"] == [True, True]                      # open: Escape only closes the list
    assert not r["afterEsc"]["open"] and r["afterEsc"]["value"].startswith("Oliver")
    assert r["none"]["options"] == [] and r["none"]["count"] == "No voices match."
    assert r["tab"] == [False, False]                    # Tab closes and moves on
    assert r["clickOpen"] and r["insideStays"] and r["outsideCloses"]
    assert r["def"]["options"] == ["DEFAULT"]
    assert r["defPicked"] == 'Default (follows "Addresses you as")'
    sets = [s for s in r["saved"] if s[0] == "set"]
    assert sets == [["set", "en-GB-OliverNeural", None, None], ["set", "", None, None]]
    # A reply with the English-only list (all_languages false) keeps every language.
    assert "if(s.all_languages||!voiceAll.length)voiceAll=s.voices;" in _voice_picker_js()


# ============================================================
# NARRATION STREAM LIFECYCLE TESTS
# ============================================================
# core/tts.py PLAYBACK STREAM LIFECYCLE: each line plays on its own
# OutputStream, opened, aborted and closed by the TTS worker thread only,
# exactly once, under one lock; cut_narration/interrupt from any thread only
# mark the line cut and wake it. _strict_sd's stream raises (and records) on
# a second close, a close/abort from another thread, or a call after close.
# (Crash 2026-12-18: a confirmation's cut_narration called sd.stop() while
# the TTS thread's sd.wait() closed the same stream: 0xC0000374.)
# The real-PortAudio soak (tools/soak_tts_streams.py) runs here only with
# MISTAI_SOAK=1 (30 s); its verdict rules are tested always.


# Wait until cond() is true (real time, short polls); False on timeout
def _until(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.001)
    return bool(cond())


# A NeuralTTS shell whose worker plays silence through a strict fake stream
def _stream_engine(monkeypatch, on_start=None):
    import numpy as np
    from queue import Queue

    monkeypatch.delenv("MISTAI_BISECT_NO_CUT_STOP", raising=False)
    sd = _strict_sd(on_start=on_start)
    monkeypatch.setattr(tts_mod, "sd", sd)
    monkeypatch.setattr(tts_mod, "rms_envelope", lambda *_a: ())
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._q, t._cv, t._outstanding, t.finished_at = Queue(), threading.Condition(), 0, None
    t._generation, t._seq, t._narration_cut_seq, t._current_narration = 0, 0, 0, False
    t._sounddevice_playing, t._engine, t._fallback_speaking = threading.Event(), None, False
    t._play = None
    silence = np.zeros(400, dtype="float32")
    t._speak_one = lambda gen, text: t._play_audio(silence, 1000, gen)
    worker = _REAL_THREAD(target=t._worker, daemon=True)
    worker.start()
    return t, sd, worker


def _playing(t, sd, n=1):
    return _until(lambda: len(sd.streams) >= n and t._playback is not None
                  and t._playback.stream is sd.streams[n - 1])


def _stream_is_clean(t, sd, worker):
    assert not sd.violations
    for s in sd.streams:
        assert s.calls.count("close") == 1 and s.calls.count("abort") <= 1
        assert s.owner == worker.ident                 # opened on the TTS thread
    assert t._playback is None and t._stream_idle.is_set()


def test_a_cut_while_playing_aborts_and_closes_once_on_the_tts_thread(monkeypatch):
    t, sd, worker = _stream_engine(monkeypatch)        # plays until cut
    t.say_narration("On it.")
    assert _playing(t, sd)
    assert t.cut_narration() == 1
    assert t.wait_until_done(5)
    assert sd.streams[0].calls == ["start", "abort", "close"]
    _stream_is_clean(t, sd, worker)


# -- What became of a line (SpeechReport): "spoken" means the audio played --

# An engine that plays ``data`` (1000 Hz); on_start decides how the stream ends
def _report_engine(monkeypatch, data, on_start=None):
    t, sd, worker = _stream_engine(monkeypatch, on_start=on_start)
    t._speak_one = lambda gen, text: t._play_audio(data, 1000, gen)
    return t


# PortAudio's side: take every block, for about ``share`` of the real length
def _plays(share=1.0, blocks=None):
    import numpy as np

    def start(stream):
        def run():
            pb, n = stream.callback.__self__, 0
            time.sleep(len(pb.data) / 1000 * share)
            try:
                while blocks is None or n < blocks:
                    stream.callback(np.zeros((50, 1), dtype="float32"), 50, None, None)
                    n += 1
            except tts_mod.sd.CallbackAbort:
                pass
            stream.finish()

        _REAL_THREAD(target=run, daemon=True).start()

    return start


@pytest.mark.parametrize("level, start, want", [
    (0.5, dict(), "played"),
    (0.0, dict(), "silent"),                       # the voice service sent silence
    (0.5, dict(share=0.0), "failed"),              # the device swallowed it at once
    (0.5, dict(blocks=1), "failed"),               # the device gave up early
])
def test_a_line_is_played_only_when_its_audio_really_went_out(monkeypatch, level, start, want):
    import numpy as np

    t = _report_engine(monkeypatch, np.full(200, level, dtype="float32"), _plays(**start))
    report = t.say("Setup closed.")
    ended = []
    report.on_end(lambda r: ended.append(r.outcome))
    assert t.wait_until_done(5) and _until(lambda: ended)
    assert ended == [want] and report.played is (want == "played")


def test_a_cut_line_reports_the_cut_whether_playing_or_queued(monkeypatch):
    t, sd, _worker = _stream_engine(monkeypatch)           # plays until cut
    playing, queued = t.say("One."), t.say("Two.")
    assert _playing(t, sd) and playing.outcome == ""       # queued is not spoken
    t.interrupt()
    assert t.wait_until_done(5) and _until(lambda: playing.outcome)
    assert (playing.outcome, queued.outcome) == ("cut", "cut")
    assert queued.describe() == "cut before it started"


def test_cut_narration_keeps_the_report_of_what_stays_queued(monkeypatch):
    t, _ = _bare_engine(monkeypatch)
    dropped, kept = t.say_narration("Working."), t.say("The alert.")
    t._current_narration = True
    t._playback = tts_mod._Playback([0.0, 0.0], 1000)
    t.cut_narration()
    assert dropped.outcome == "cut" and kept.outcome == ""
    assert t._q.queue[0].report is kept and t._q.queue[0][0] == t._generation


def test_a_line_no_voice_could_say_reports_failed(monkeypatch):
    t, _sd, _worker = _stream_engine(monkeypatch)
    t._speak_one = lambda gen, text: 1 / 0
    report = t.say("Hello.")
    assert _until(lambda: report.outcome == "failed") and t.dropped == 1


@pytest.mark.parametrize("took, stale, want", [(3.0, False, "played"), (0.0, False, "failed"),
                                               (3.0, True, "cut")])
def test_the_built_in_voice_reports_too(monkeypatch, took, stale, want):
    t, _ = _bare_engine(monkeypatch)
    clock = [100.0]
    monkeypatch.setattr(tts_mod.time, "monotonic", lambda: clock[0])

    def run():
        clock[0] += took
        t._generation += int(stale)

    t._ensure_engine = lambda: True
    t._engine = SimpleNamespace(say=lambda _t: None, runAndWait=run)
    t._fallback("one two three four", 0)
    assert t._ended[0] == want


def test_a_line_is_stamped_and_queued_in_one_step(monkeypatch):
    """A cut between the two left a line that must be heard out of date."""
    t, _ = _bare_engine(monkeypatch)
    held = []
    real = t._q.put
    t._q.put = lambda item: (held.append(t._cv._is_owned()), real(item))
    t.say("The alert.")
    t.say_narration("Working.")
    assert held == [True, True]


def test_spoke_is_logged_after_the_audio_and_never_for_a_cut_line(capsys):
    api = _verb_api("normal")
    reports = []
    api.tts.say = lambda text, interrupt=False: reports.append(tts_mod.SpeechReport()) or reports[-1]
    assert api.speak("Setup closed.", kind="alert") is reports[0]
    api.speak("Setup stopped.", kind="alert")
    out = capsys.readouterr().out
    assert "[Speech] queued alert at normal: 2 words" in out and "spoke" not in out
    reports[0].end("played", 1.5, 1.5)
    reports[1].end("cut", 0.4, 1.5)
    out = capsys.readouterr().out
    assert "[Speech] spoke alert at normal: 2 words (1.5s)" in out
    assert "[Speech] alert NOT spoken in full: cut after 0.4s of 1.5s" in out
    assert out.count("spoke ") == 1 and "Setup" not in out


def test_a_cut_twice_in_a_row_aborts_once(monkeypatch):
    t, sd, worker = _stream_engine(monkeypatch)
    t.say_narration("On it.")
    assert _playing(t, sd)
    t.cut_narration()
    t.cut_narration()
    t.interrupt()
    assert t.wait_until_done(5)
    assert sd.streams[0].calls == ["start", "abort", "close"]
    _stream_is_clean(t, sd, worker)


def test_a_cut_after_the_line_finished_is_a_no_op(monkeypatch):
    t, sd, worker = _stream_engine(monkeypatch, on_start=lambda s: s.finish())
    t.say_narration("On it.")
    assert t.wait_until_done(5)
    assert t.cut_narration() == 0
    t.interrupt()
    assert sd.streams[0].calls == ["start", "close"]   # ended by itself: no abort
    _stream_is_clean(t, sd, worker)


def test_a_cut_from_two_threads_at_once_aborts_and_closes_once(monkeypatch):
    t, sd, worker = _stream_engine(monkeypatch)
    t.say_narration("On it.")
    assert _playing(t, sd)
    gate = threading.Barrier(2)

    def _cut(fn):
        gate.wait()
        fn()

    threads = [_REAL_THREAD(target=_cut, args=(t.cut_narration,)),
               _REAL_THREAD(target=_cut, args=(t.interrupt,))]
    for th in threads:
        th.start()
    for th in threads:
        th.join(5)
    assert t.wait_until_done(5)
    assert sd.streams[0].calls == ["start", "abort", "close"]
    _stream_is_clean(t, sd, worker)


def test_a_confirmation_right_after_a_cut_opens_only_after_the_close(monkeypatch):
    def _start(stream):
        if len(stream.sd.streams) > 1:                 # the confirmation plays out
            _REAL_THREAD(target=lambda: (time.sleep(0.01), stream.finish()),
                         daemon=True).start()

    t, sd, worker = _stream_engine(monkeypatch, on_start=_start)
    t.say_narration("On it.")
    assert _playing(t, sd)
    t.cut_narration()                                  # what Api.speak() does ...
    t.say("Run this command?")                         # ... then the confirmation
    assert t.wait_until_done(5)
    assert len(sd.streams) == 2
    first, second = sd.streams
    assert first.calls == ["start", "abort", "close"] and second.calls == ["start", "close"]
    order = sd.timeline
    assert order.index(("close", id(first))) < order.index(("open", id(second)))
    _stream_is_clean(t, sd, worker)


def test_two_hundred_rapid_start_and_cut_cycles_stay_clean(monkeypatch):
    import random

    rng = random.Random(7)
    final = []

    def _start(stream):
        if final:
            stream.finish()                            # the last line plays out
        elif rng.random() < 0.5:                         # half end by themselves, racing the cut
            delay = rng.random() * 0.002
            _REAL_THREAD(target=lambda: (time.sleep(delay), stream.finish()),
                         daemon=True).start()

    t, sd, worker = _stream_engine(monkeypatch, on_start=_start)
    for i in range(200):
        t.say_narration("Still working.")
        _until(lambda: getattr(t, "_playback", None) is not None or not t.speaking,
               timeout=0.2)
        if i % 3 == 0:
            t.interrupt()
        else:
            t.cut_narration()
    final.append(1)
    t.say("Done.")
    assert t.wait_until_done(10)
    assert sd.streams and not t.speaking
    _stream_is_clean(t, sd, worker)


def test_the_bisect_switch_drops_queued_narration_but_lets_the_playing_line_finish(
        monkeypatch):
    t, sd, worker = _stream_engine(monkeypatch)
    t.say_narration("On it.")
    assert _playing(t, sd)
    t.say_narration("Navigating to the page")
    monkeypatch.setenv("MISTAI_BISECT_NO_CUT_STOP", "1")
    assert t.cut_narration() == 1                      # only the queued line
    assert sd.streams[0].calls == ["start"]            # still playing
    sd.streams[0].finish()
    assert t.wait_until_done(5)
    assert len(sd.streams) == 1 and sd.streams[0].calls == ["start", "close"]
    _stream_is_clean(t, sd, worker)


def test_bisect_switch_reads_the_environment_at_call_time(monkeypatch):
    monkeypatch.delenv("MISTAI_BISECT_NO_CUT_STOP", raising=False)
    assert tts_mod.bisect_no_cut_stop() is False
    for value, want in (("1", True), ("on", True), ("0", False), ("", False)):
        monkeypatch.setenv("MISTAI_BISECT_NO_CUT_STOP", value)
        assert tts_mod.bisect_no_cut_stop() is want


def test_a_new_stream_waits_briefly_for_the_previous_close(monkeypatch, capsys):
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    _lock, idle = t._stream_state()
    idle.clear()                                       # a close still running
    assert t._wait_stream_idle(timeout=0.05) is False
    assert "[TTS] previous playback still closing after 0.1s" in capsys.readouterr().out
    _REAL_THREAD(target=lambda: (time.sleep(0.02), idle.set()), daemon=True).start()
    assert t._wait_stream_idle(timeout=2) is True


def test_a_stream_that_fails_to_start_is_closed_once_and_the_error_raised(monkeypatch):
    def _boom(stream):
        raise OSError("device gone")

    sd = _strict_sd(on_start=_boom)
    monkeypatch.setattr(tts_mod, "sd", sd)
    t = tts_mod.NeuralTTS.__new__(tts_mod.NeuralTTS)
    t._cv, t._generation, t._play = threading.Condition(), 0, None
    t._sounddevice_playing = threading.Event()
    with pytest.raises(OSError):
        t._play_audio([0.0, 0.0], 1000, 0)
    assert sd.streams[0].calls == ["start", "close"] and not sd.violations
    assert t._playback is None and t._stream_idle.is_set()


def test_the_playback_callback_copies_blocks_then_ends_like_sd_play(monkeypatch):
    import numpy as np

    sd = _strict_sd()
    monkeypatch.setattr(tts_mod, "sd", sd)
    pb = tts_mod._Playback(np.arange(1, 6, dtype="float32"), 1000)
    out = np.full((3, 1), 9.0, dtype="float32")
    pb.callback(out, 3, None, None)
    assert out[:, 0].tolist() == [1.0, 2.0, 3.0]
    pb.callback(out, 3, None, None)
    assert out[:, 0].tolist() == [4.0, 5.0, 0.0]        # the rest padded with silence
    with pytest.raises(sd.CallbackAbort):
        pb.callback(out, 3, None, None)
    assert out[:, 0].tolist() == [0.0, 0.0, 0.0]
    stereo = tts_mod._Playback(np.zeros((4, 2), dtype="float64"), 1000)
    assert stereo._frames.shape == (4, 2) and stereo._frames.dtype == np.float32


def test_tts_never_uses_sounddevices_global_play_wait_or_stop():
    import inspect

    src = inspect.getsource(tts_mod)
    for call in ("sd.play(", "sd.wait(", "sd.stop("):
        assert call not in src


# tools/soak_tts_streams.py loaded by path (tools/ is not a package)
def _soak_module():
    import importlib.util

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "tools", "soak_tts_streams.py")
    spec = importlib.util.spec_from_file_location("_mist_soak_tts_streams", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_soak_verdict_names_the_crash_a_hang_and_a_grown_crash_log():
    soak = _soak_module()
    good = {"dropped": 0, "errors": 0, "drained": True, "stream_left_open": False,
            "threads_stuck": 0}
    assert soak.verdict(0, False, good, False) == (True, "ok")
    # Windows reports the DWORD 0xC0000374; a signed -1073740940 is the same crash.
    for code in (0xC0000374, -1073740940):
        assert soak.verdict(code, False, None, False) == (
            False, "crash: heap corruption (0xC0000374)")
    assert soak.verdict(None, True, None, False)[1].startswith("hang")
    assert soak.verdict(1, False, good, False) == (False, "exit code 0x00000001")
    assert soak.verdict(0, False, good, True) == (False, "the real crash.log grew")
    assert soak.verdict(0, False, None, False) == (False, "no stats line from the child")
    assert soak.verdict(0, False, dict(good, dropped=2, drained=False), False) == (
        False, "dropped lines, not drained")
    assert soak.tts_label_counts("[TTS] Utterance dropped (X)\n[TTS] Utterance dropped (Y)\n"
                                 "other\n") == {"Utterance dropped": 2}


@pytest.mark.skipif(os.environ.get("MISTAI_SOAK", "").strip() != "1",
                    reason="real PortAudio crash soak (30 s); set MISTAI_SOAK=1")
def test_real_speech_streams_survive_a_30s_cut_and_interrupt_soak():
    # A child process plays silence on real PortAudio while threads cut,
    # interrupt and start confirmation lines (tools/soak_tts_streams.py).
    soak = _soak_module()
    r = soak.run_soak(30)
    assert r["ok"], soak.summary_line(r)
    assert r["stats"]["spoken"] > 0 and r["stats"]["cuts"] > 0
    assert r["stats"]["interrupts"] > 0 and r["stats"]["sd_stop_calls"] == 0


# Title: speech trimming -- audio builders
def _trim_pcm(*parts):
    """16 kHz mono PCM from (seconds, amplitude) square-wave parts."""
    out = bytearray()
    for seconds, amp in parts:
        for i in range(int(16000 * seconds)):
            out += int(amp if (i // 8) % 2 else -amp).to_bytes(2, "little", signed=True)
    return bytes(out)


# Title: speech trimming -- a real listen() over a built clip
def _trim_listen(rec, pcm):
    """What listen() keeps of the clip, as (seconds of loud audio kept, audio)."""
    import audioop
    import io

    class Source(sr.AudioSource):
        __init__ = lambda self: None
        SAMPLE_RATE, SAMPLE_WIDTH, CHUNK = 16000, 2, 1024
        stream = SimpleNamespace(read=lambda n, f=io.BytesIO(pcm): f.read(n * 2))

    data = rec.listen(Source(), timeout=4, phrase_time_limit=20).frame_data
    loud = sum(1 for i in range(0, len(data) - 2047, 2048)
               if audioop.rms(data[i:i + 2048], 2) > 300)
    return loud * 0.064, data


# Title: speech trimming -- quieter last words are kept
@pytest.mark.parametrize("pause", [0.8, 1.0, 2.0])
def test_quieter_last_words_are_not_trimmed(pause):
    pcm = _trim_pcm((0.3, 10), (2.0, 4000), (1.0, 900), (3.0, 10))
    kept = {}
    for name, rec in (("old", sr.Recognizer()),
                      ("new", api_mod.keep_whole_speech(sr.Recognizer()))):
        rec.energy_threshold = 300
        rec.pause_threshold, rec.non_speaking_duration = pause, 0.5
        kept[name] = _trim_listen(rec, pcm)[0]
    assert kept["old"] < 2.6                     # the climbing threshold cuts the tail
    assert kept["new"] >= 2.9                    # all 3.0 s of speech


# Title: speech trimming -- a short word ends the listen
def test_a_short_word_counts_as_speech():
    pcm = _trim_pcm((0.3, 10), (0.2, 4000), (1.5, 10), (1.0, 4000), (2.0, 10))
    new = api_mod.keep_whole_speech(sr.Recognizer())
    new.energy_threshold = 300
    old = sr.Recognizer()
    old.energy_threshold, old.dynamic_energy_threshold = 300, False
    assert _trim_listen(new, pcm)[0] < 0.4       # the short word itself
    assert _trim_listen(old, pcm)[0] >= 0.9      # skipped it, took the next sound


# Title: speech trimming -- every recording recognizer is set up
def test_every_listen_recognizer_keeps_whole_speech(monkeypatch):
    api = Api.__new__(Api)
    for rec in (api._ptt_recognizer(), api._confirm_recognizer()):
        assert rec.dynamic_energy_threshold is False
        assert rec.phrase_threshold == config.SPEECH_PHRASE_THRESHOLD
    wake = _make_api(monkeypatch, [], [300])
    wake._google_wake_loop()
    assert wake.rec.dynamic_energy_threshold is False
    assert wake.rec.phrase_threshold == config.SPEECH_PHRASE_THRESHOLD
    source = inspect.getsource(api_mod)          # none is built without the helper
    assert source.count("sr.Recognizer()") == source.count("keep_whole_speech(sr.Recognizer())")


# Title: speech trimming -- a double clap still ends the listen unsent
def test_double_clap_still_fires_with_short_sounds_accepted():
    from core.greeting import ClapDetector, ClapTap

    pcm = _trim_pcm((1.0, 10), (0.03, 20000), (0.4, 10), (0.03, 20000), (2.0, 10))
    rec = api_mod.keep_whole_speech(sr.Recognizer())
    rec.energy_threshold = 300
    rec.pause_threshold = rec.non_speaking_duration = 0.8
    import io
    buf = io.BytesIO(pcm)
    tap = ClapTap(SimpleNamespace(read=lambda n: buf.read(n * 2)), ClapDetector("medium"),
                  2, 16000, clock=lambda: buf.tell() / 32000.0)

    class Source(sr.AudioSource):
        __init__ = lambda self: None
        SAMPLE_RATE, SAMPLE_WIDTH, CHUNK = 16000, 2, 1024
        stream = tap

    rec.listen(Source(), timeout=4, phrase_time_limit=6)
    assert tap.fired


# Title: speech trimming -- the stop still ends a listen at once
def test_stop_still_ends_a_listen_with_the_fixed_threshold():
    rec = api_mod.keep_whole_speech(sr.Recognizer())
    rec.energy_threshold = 300
    rec.pause_threshold, rec.non_speaking_duration = 2.0, 0.5
    stop, reads = threading.Event(), []
    loud = _trim_pcm((0.064, 4000))

    def read(n):
        reads.append(n)
        if len(reads) == 20:
            stop.set()
        return loud

    class Source(sr.AudioSource):
        __init__ = lambda self: None
        SAMPLE_RATE, SAMPLE_WIDTH, CHUNK = 16000, 2, 1024
        stream = _StoppableStream(SimpleNamespace(read=read), stop, rec, 2)

    rec.listen(Source(), timeout=4, phrase_time_limit=30)
    assert len(reads) == 20 and Source.stream.speech


# ============================================================
# NOTHING SAID AFTER A PRESS IS LOST
# ============================================================
# Real bug (2026-12-26, Bluetooth headset, music): the 0.3 s noise adjustment
# waited 2 s for the headset, threw its sound away and set the threshold from
# it; listen() then kept only the last words. Real PressRecognizer and
# _listen_once on made-up sound, for both engines.

PRESS_RATE, PRESS_CHUNK_S = 16000, 1024 / 16000


def _press_pcm(*parts, music=0):
    """parts: (seconds, level). Speech (level > 0) has a gap every half second,
    like words; ``music`` is a steady tone under all of it."""
    import numpy as np

    out = []
    for sec, level in parts:
        t = np.arange(int(sec * PRESS_RATE)) / PRESS_RATE
        out.append(level * 1.41 * np.sin(2 * np.pi * 300 * t) * (np.mod(t, 0.5) < 0.35))
    x = np.concatenate(out)
    x = x + music * 1.41 * np.sin(2 * np.pi * 110 * np.arange(len(x)) / PRESS_RATE)
    return np.clip(x, -32767, 32767).astype("<i2").tobytes()


class _PressStream:
    """Plays pcm, then a steady ``after`` level; keeps what it delivered."""

    def __init__(self, pcm, music=0, on_read=None):
        self.pcm, self.on_read = pcm + _press_pcm((40, 0), music=music), on_read
        self.pos = self.reads = 0

    def read(self, n):
        self.reads += 1
        if self.on_read:
            self.on_read(self.reads)
        out = self.pcm[self.pos:self.pos + n * 2]
        self.pos += len(out)
        return out

    @property
    def delivered(self):
        return self.pcm[:self.pos]

    def close(self):
        pass


def _press_api(monkeypatch, engine, stream):
    """(api, clips): a press on the real path; each engine records its clip."""
    api = _ptt_api(monkeypatch)
    api.microphone = _SecondPressMic([stream])
    api.ptt_recognizer = None                      # the real one, made on first use
    api._ptt_stop = threading.Event()
    clips = []
    rec = api._ptt_recognizer()
    if engine == "google":
        rec.recognize_google = lambda audio: clips.append(audio.frame_data) or "open notepad"
    else:
        monkeypatch.setattr(stt_mod, "_selected", stt_mod.LOCAL)
        monkeypatch.setattr(stt_mod, "to_samples", lambda audio: audio.frame_data)
        monkeypatch.setattr(stt_mod.ENGINE, "transcribe",
                            lambda clip, *a: clips.append(clip) or "open notepad")
    return api, clips


class _LevelFinder:
    """The voice detector, faked: "voice" is anything clearly over ``music``."""
    ready = True

    def __init__(self, music=0):
        self.bar = music * 1.5 + 200

    def spans(self, pcm):
        import audioop

        size, out = 1024, []
        for i in range(0, len(pcm) - size, size):
            if audioop.rms(pcm[i:i + size], 2) > self.bar:
                out.append((i / 32000.0, (i + size) / 32000.0))
        return out


both_engines = pytest.mark.parametrize("engine", ["google", "local"])
both_detectors = pytest.mark.parametrize("detector", ["voice", "loudness"])


def _use(monkeypatch, detector, music=0):
    if detector == "voice":
        monkeypatch.setattr(stt_mod, "VOICE", _LevelFinder(music))


# Title: nothing lost -- talking at once, in a quiet room and over steady music
@both_engines
@both_detectors
@pytest.mark.parametrize("music", [0, 1200], ids=["quiet", "music"])
def test_words_said_at_once_are_all_in_the_clip(monkeypatch, capsys, engine, detector, music):
    _use(monkeypatch, detector, music)
    said = _press_pcm((4.0, 3500), music=music)
    stream = _PressStream(said, music)
    api, clips = _press_api(monkeypatch, engine, stream)
    api.push_to_talk()
    assert [a[0] for a in api.asked] == ["open notepad"]
    assert clips == [stream.delivered]                    # every chunk, from the first one
    assert clips[0].startswith(said)
    # The last "word" ends at 3.85 s; the clip ends by the 2 s pause after it.
    assert 5.8 < len(clips[0]) / 32000 < 6.6
    assert "notepad" not in capsys.readouterr().out       # heard words are never logged


# Title: nothing lost -- a loud mic start and music, then speech below the start's level
@both_engines
@both_detectors
def test_a_loud_start_does_not_set_the_threshold(monkeypatch, engine, detector):
    _use(monkeypatch, detector, 800)
    pcm = _press_pcm((0.5, 0), music=8000) + _press_pcm((1.0, 0), (4.0, 2500), music=800)
    api, clips = _press_api(monkeypatch, engine, _PressStream(pcm, 800))
    api.push_to_talk()
    assert len(clips) == 1 and clips[0].startswith(pcm)


# Title: nothing lost -- a pause mid-sentence over music does not end it
@both_detectors
def test_a_pause_over_music_does_not_end_the_clip(monkeypatch, detector):
    _use(monkeypatch, detector, 1000)
    said = _press_pcm((2.0, 3500), (1.4, 0), (1.5, 3500), music=1000)
    api, clips = _press_api(monkeypatch, "google", _PressStream(said, 1000))
    api.push_to_talk()
    assert clips and clips[0].startswith(said)


# Title: nothing lost -- the library's way did lose the start (the bug)
def test_the_old_way_lost_the_start_of_the_sentence():
    pcm = _press_pcm((0.5, 0), music=8000) + _press_pcm((3.0, 2500), (0.6, 6000), music=800)
    mic = _SecondPressMic([_PressStream(pcm, 800)])
    rec = api_mod.keep_whole_speech(sr.Recognizer())
    rec.pause_threshold = 2.0
    with mic as src:
        rec.adjust_for_ambient_noise(src, duration=0.3)
        old = rec.listen(src, timeout=6, phrase_time_limit=30).frame_data
    assert len(old) / 32000 < 2.0                         # of 3.6 s of speech


# Title: noise only -- nothing is recognized
@both_engines
@both_detectors
@pytest.mark.parametrize("level", [0, 100, 1500, 5000])
def test_noise_or_steady_music_alone_is_nothing_heard(monkeypatch, engine, detector, level):
    _use(monkeypatch, detector, level)
    stream = _PressStream(b"", level)
    api, clips = _press_api(monkeypatch, engine, stream)
    api.push_to_talk()
    assert clips == [] and api.asked == []                # no recognition call at all
    assert _states(api)[-1] == NOTHING
    assert 5.9 < len(stream.delivered) / 32000 < 6.2      # after the usual 6 s


# Title: noise only -- a beat is not the start of a sentence
def test_a_beat_before_the_speech_does_not_end_the_clip(monkeypatch):
    beat = _press_pcm((0.9, 0), music=300) + _press_pcm((0.2, 0), music=700)
    said = beat + _press_pcm((3.0, 0), (2.0, 5000), music=600)
    api, clips = _press_api(monkeypatch, "google", _PressStream(said, 600))
    api.push_to_talk()
    assert clips and clips[0].startswith(said)


# Title: noise only -- the real voice detector finds no voice in it
def test_the_real_detector_finds_no_voice_in_noise_or_music(monkeypatch):
    pytest.importorskip("faster_whisper")
    finder = stt_mod.VoiceFinder()
    assert not finder.ready and finder.load() and finder.ready
    monkeypatch.setattr(stt_mod, "VOICE", finder)
    api, clips = _press_api(monkeypatch, "google", _PressStream(b"", 1500))
    api.push_to_talk()
    assert clips == [] and _states(api)[-1] == NOTHING


# Title: voice detector -- a failure mid-press falls back to loudness, nothing lost
def test_a_failing_detector_falls_back_to_loudness(monkeypatch, capsys):
    finder = _LevelFinder()
    calls = []

    def spans(pcm):
        calls.append(1)
        raise RuntimeError("open notepad")

    finder.spans = spans
    monkeypatch.setattr(stt_mod, "VOICE", finder)
    said = _press_pcm((3.0, 3500))
    api, clips = _press_api(monkeypatch, "google", _PressStream(said))
    api.push_to_talk()
    assert len(calls) == 1 and clips and clips[0].startswith(said)
    out = capsys.readouterr().out
    assert "voice detector failed (RuntimeError)" in out and "notepad" not in out


# Title: voice detector -- one that cannot load never raises
def test_a_detector_that_cannot_load_is_just_not_ready(monkeypatch, capsys):
    def broken():
        raise ImportError("x")

    monkeypatch.setattr(stt_mod, "_import_faster_whisper", broken)
    finder = stt_mod.VoiceFinder()
    assert finder.load() is False and not finder.ready
    assert "voice detector unavailable (ImportError)" in capsys.readouterr().out


# Title: voice detector -- loaded for Google too
@both_engines
def test_the_detector_is_loaded_whichever_engine_is_selected(monkeypatch, engine):
    loaded = []
    monkeypatch.setattr(stt_mod, "_selected", engine)
    monkeypatch.setattr(stt_mod, "VOICE", SimpleNamespace(preload=lambda: loaded.append("voice")))
    monkeypatch.setattr(stt_mod.ENGINE, "preload", lambda on_failed=None: loaded.append("model"))
    Api.start_speech_engine(Api.__new__(Api))
    assert loaded == (["voice", "model"] if engine == "local" else ["voice"])


# Title: a second press -- ends it at once with everything said so far
@both_detectors
def test_a_second_press_keeps_everything_said(monkeypatch, detector):
    _use(monkeypatch, detector)
    said = _press_pcm((5.0, 3500))
    api, clips = _press_api(monkeypatch, "google", None)
    stream = _PressStream(said, on_read=lambda n: n == 30 and api.push_to_talk())
    api.microphone.streams = [stream]
    api.push_to_talk()
    assert stream.reads == 30 and clips == [stream.delivered]


# Title: "listening" shows only once the mic delivers sound
def test_listening_shows_at_the_first_sound_not_when_the_mic_opens(monkeypatch):
    seen = {}

    def on_read(n):
        seen[n] = (_states(api)[-1], api._ptt_mic_live)

    stream = _PressStream(b"\x00\x00" * 1024 * 4 + _press_pcm((3.0, 3500)), on_read=on_read)
    api, clips = _press_api(monkeypatch, "google", stream)
    api.push_to_talk()
    assert seen[1] == seen[5] == ('handleListenState("waiting","")', False)
    assert seen[6] == ('handleListenState("listening","")', True)
    assert clips and _states(api).count('handleListenState("listening","")') == 1


# Title: a muted mic still gets to "listening"
def test_digital_silence_counts_as_live_after_half_a_second():
    live = []
    stream = _StoppableStream(_Stream("q" * 20), threading.Event(), sr.Recognizer(), 2,
                              on_live=lambda: live.append(1), silence_bytes=16000)
    for _ in range(7):
        stream.read(1024)
    assert live == []
    for _ in range(5):
        stream.read(1024)
    assert live == [1]


# Title: a slow microphone start is logged as a number
def test_a_slow_microphone_start_is_logged(monkeypatch, capsys):
    clock = _Clock()
    monkeypatch.setattr(api_mod.time, "monotonic", clock)
    done = []
    live = Api.__new__(Api)._ptt_live_callback(lambda: done.append(1))
    clock.t += 2.04
    live()
    assert done == [1]
    assert "[PushToTalk] The microphone took 2.0s to start" in capsys.readouterr().out


# Title: page updates never hold up the microphone
def test_waiting_and_listening_updates_are_not_waited_for(monkeypatch):
    window = _SlowWindow()
    api = _page_api(monkeypatch, window)
    monkeypatch.setattr(Api, "NOTIFY_WAIT_S", 5)
    t0 = time.monotonic()
    api._notify_js('handleListenState("waiting","")')
    api._notify_js('handleListenState("listening","")')
    assert time.monotonic() - t0 < 1.0
    window.release.set()


# Title: the Welcome home loop hands over its open microphone
@pytest.mark.parametrize("claps_only", [False, True])
def test_a_press_gets_the_wake_loops_open_microphone(monkeypatch, claps_only):
    """No close and reopen: the clip goes on exactly where the loop stopped."""
    said = _press_pcm((3.0, 3500))
    api, clips = _press_api(monkeypatch, "google", None)
    monkeypatch.setattr(api_mod.threading, "Thread", _REAL_TEST_THREAD)
    pressed = []

    def on_read(n):
        if n == 4:                      # the loop is reading when Alt+M is pressed
            pressed.append(stream.pos)
            press.start()
            assert api._ptt_started.wait(5)

    stream = _PressStream(b"\x01\x00" * 1024 * 4 + said, on_read=on_read)
    mic = api.microphone = _SecondPressMic([stream])
    api._ptt_started = threading.Event()
    real_set = api._ptt_waiting.set
    api._ptt_waiting.set = lambda: (real_set(), api._ptt_started.set())
    press = threading.Thread(target=api._ptt_turn, daemon=True)
    api._conversation_lock.acquire()
    api._wake_enabled = threading.Event()
    api._wake_enabled.set()
    with api._mic_lock:                 # as the loop holds it
        if claps_only:
            api._mic_lock.release()
            detector = SimpleNamespace(clap_events=0, other_events=0, sensitivity="medium",
                                       feed=lambda *a, **k: None)
            api._clap_only_pass(detector, None)
            api._mic_lock.acquire()
        else:
            with api._wake_microphone() as src:
                talk = api._yield_to_talk(src, sr.Recognizer())
                while src.stream.read(1024):
                    pass
            assert talk.stopped
        press.join(10)
    assert not press.is_alive() and len(mic.opened) == 1       # opened once in all
    assert clips and clips[0].startswith(said)
    assert [a[0] for a in api.asked] == ["open notepad"]
    assert api._mic_handover is None


_REAL_TEST_THREAD = threading.Thread


# Title: the handover never leaves a press waiting
def test_a_handover_that_comes_to_nothing_falls_back_to_opening_the_mic():
    offer = api_mod._MicHandover()
    offer.finish()
    assert offer.take() is None                    # already closed
    offer, got = api_mod._MicHandover(), []
    t = threading.Thread(target=lambda: got.append(offer.take()), daemon=True)
    t.start()
    assert offer.wanted.wait(5)
    offer.finish()                                 # the loop failed: nothing to give
    t.join(5)
    assert got == [None]


# Title: confirmations are as strict as before
def test_confirmations_do_not_use_the_press_recognizer():
    api = Api.__new__(Api)
    assert type(api._confirm_recognizer()) is sr.Recognizer
    rec = api._ptt_recognizer()
    assert type(rec) is stt_mod.PressRecognizer
    # The threshold a press leaves for MISTAI_CONFIRM_LISTEN is never under 300.
    with _SecondPressMic([_PressStream(_press_pcm((1.0, 3500)))]) as src:
        rec.pause_threshold = 2.0
        rec.listen(src, timeout=6)
    assert rec.energy_threshold >= 300


# ============================================================
# ON-PC SPEECH ENGINE
# ============================================================
# core/stt.py: the engine choice, what counts as heard (noise, silence and
# doubtful results never count as a yes), no audio to Google while the on-PC
# engine is selected, and name hints built at run time.

from pathlib import Path  # noqa: E402

from core import stt  # noqa: E402


# Title: one model segment with its scores
def _segment(text, lp=-0.3, ns=0.02, cr=1.0):
    return SimpleNamespace(text=text, avg_logprob=lp, no_speech_prob=ns, compression_ratio=cr)


# Title: an on-PC engine with a fake model and detector
def _fake_engine(monkeypatch, segments, speech_s=1.5):
    calls = []

    def run(samples, **kw):
        calls.append(kw)
        return iter(segments), None

    engine = stt.LocalSpeech()
    engine._model = SimpleNamespace(transcribe=run)
    engine.speech_seconds = lambda samples: speech_s
    monkeypatch.setattr(stt, "ENGINE", engine)
    monkeypatch.setattr(stt, "_selected", stt.LOCAL)
    return calls


# Title: a recognizer that fails the test if audio would go to Google
class _NoGoogle:
    def recognize_google(self, audio):
        raise AssertionError("audio sent to Google")


# Title: a silent clip as SpeechRecognition records it
def _stt_clip(seconds=1.0):
    return sr.AudioData(b"\0\0" * int(16000 * seconds), 16000, 2)


@pytest.mark.parametrize("segments, speech_s", [
    ([_segment(" Yes.")], 0.0),                        # no speech detected
    ([_segment(" Yes.")], 0.2),                        # a blip
    ([_segment(" you", lp=-0.98, ns=0.61)], 1.5),      # made up from silence
    ([_segment(" Okay.", lp=-1.49, ns=0.59)], 1.5),    # made up from noise
    ([_segment(" Yes.", lp=-0.9)], 1.5),               # doubtful words
    ([_segment(" Yes.", ns=0.5)], 1.5),                # doubtful that it was speech
    ([_segment(" Yes."), _segment(" wait", lp=-1.2)], 1.5),   # a doubtful part is not dropped
    ([_segment(" Sure thing", cr=3.0)], 1.5),          # a repeating loop
    ([], 1.5),
])
def test_noise_or_doubt_is_never_an_answer(segments, speech_s):
    assert stt.judge(segments, speech_s, answer=True)[0] is None


def test_clear_answers_are_heard_and_an_unsure_no_still_refuses():
    assert stt.judge([_segment(" Yes.")], 1.4, answer=True) == ("Yes", None)
    assert stt.judge([_segment(" Yes, send it.")], 2.5, answer=True) == ("Yes, send it", None)
    assert stt.judge([_segment(" No.", lp=-1.4, ns=0.7)], 1.0, answer=True) == ("No", None)
    mixed = [_segment(" Yes.", lp=-0.2), _segment(" No, don't.", lp=-1.3)]
    text, _ = stt.judge(mixed, 2.0, answer=True)
    assert config.confirmation_answer(text) == "no"      # never a yes


def test_a_command_drops_doubtful_segments_and_the_echoed_hint_line():
    segs = [_segment(" Open Discord."), _segment(" you", lp=-1.3, ns=0.7)]
    assert stt.judge(segs, 2.0) == ("Open Discord", None)
    assert stt.judge([_segment(" Names that may come up: Zed.")], 2.0)[0] is None
    assert stt.judge([_segment(" ...")], 2.0)[0] is None
    assert stt.judge([_segment(" What's on my screen?")], 2.0)[0] == "What's on my screen?"


def test_a_confirmation_nobody_can_hear_waits_for_a_button(monkeypatch):
    _broken_engine(monkeypatch)
    assert not stt.ENGINE.load()
    api = Api.__new__(Api)
    api._answer_lock, api._answer_event = threading.Lock(), threading.Event()
    api._awaiting_text_answer = threading.Event()
    api._pending_answer = api._pending_source = None
    api._window = None
    api._notify_js = lambda js: None
    api.speak = lambda text: None
    api.tts = SimpleNamespace(speaking=False)
    api._voice_start = api._voice_mark = lambda *a, **k: None
    waits = []
    api._answer_event.wait = lambda timeout=None: waits.append(timeout)
    assert api.ask_confirmation("Delete it?", "voice") == (None, "voice")
    assert waits and waits[0] > Api.CONFIRM_TEXT_TIMEOUT - 5      # not the 10 s listen


def test_noise_never_reaches_the_model(monkeypatch):
    calls = _fake_engine(monkeypatch, [_segment(" Yes.")], speech_s=0.0)
    with pytest.raises(sr.UnknownValueError):
        stt.transcribe(_NoGoogle(), _stt_clip(), answer=True)
    assert calls == []


def test_name_hints_go_to_commands_only(monkeypatch):
    calls = _fake_engine(monkeypatch, [_segment(" Yes.")])
    hints = lambda: ["Zorblat", "Quillby"]
    assert stt.transcribe(_NoGoogle(), _stt_clip(), answer=True, hints=hints) == "Yes"
    assert stt.transcribe(_NoGoogle(), _stt_clip(), hints=hints) == "Yes"
    assert calls[0]["initial_prompt"] is None
    # The most useful name goes last (an over-long context is cut at the front).
    assert calls[1]["initial_prompt"] == "Names that may come up: Quillby, Zorblat."


def test_google_is_used_only_when_selected(monkeypatch):
    monkeypatch.setattr(stt, "_selected", stt.GOOGLE)
    rec = SimpleNamespace(recognize_google=lambda audio: "from google")
    assert stt.transcribe(rec, _stt_clip()) == "from google"
    for value in (None, "", "local", "Whisper", "off"):
        assert stt.select(value) == stt.LOCAL            # anything unsure stays on the PC
    assert stt.select("google") == stt.GOOGLE


# Title: the on-PC engine selected and unable to load
def _broken_engine(monkeypatch):
    engine = stt.LocalSpeech()
    loads = []

    def create():
        loads.append(1)
        raise OSError("no model")

    engine._create = create
    monkeypatch.setattr(stt, "ENGINE", engine)
    monkeypatch.setattr(stt, "_selected", stt.LOCAL)
    return loads


def test_a_load_failure_says_so_and_never_falls_back(monkeypatch, capsys):
    loads = _broken_engine(monkeypatch)
    for _ in range(2):
        with pytest.raises(stt.LocalUnavailable):
            stt.transcribe(_NoGoogle(), _stt_clip())
    assert loads == [1] and stt.ENGINE.failed                # tried once
    assert "OSError" in capsys.readouterr().out
    api = Api.__new__(Api)
    notes, said = [], []
    api._notify_js = notes.append
    api.speak = said.append
    api._mic_lock = None                                     # the mic must not be touched
    assert api._listen_once(ptt=True) is None
    assert api._listen_once(timeout=10) is None
    assert said == [stt.UNAVAILABLE_MESSAGE] and len(notes) == 1       # told once
    assert "Switch to Google" in notes[0]
    api.tts = SimpleNamespace(interrupt=lambda: None)
    assert api.push_to_talk()["message"] == stt.UNAVAILABLE_MESSAGE


def test_the_model_loads_once_for_concurrent_callers():
    engine = stt.LocalSpeech()
    loads, gate = [], threading.Event()

    def create():
        loads.append(1)
        gate.wait(2)
        return object()

    engine._create = create
    engine.preload()                                         # returns at once
    waiter = threading.Thread(target=engine.load)
    waiter.start()
    gate.set()
    waiter.join(2)
    assert engine.load() and engine.ready and loads == [1]


def test_the_engine_setting_saves_and_refuses_unknown_values(monkeypatch):
    rows = {}
    api = Api.__new__(Api)
    api.memory = SimpleNamespace(get_profile=lambda k, d=None: rows.get(k, d),
                                 set_profile=rows.__setitem__)
    started = []
    api.start_speech_engine = lambda: started.append(stt.selected())
    assert api._saved_speech_engine() == "local"             # the default
    assert api.set_speech_engine("google")["engine"] == "google"
    assert rows == {"speech_engine": "google"}
    assert not api.set_speech_engine("azure")["success"] and stt.selected() == stt.GOOGLE
    assert api.set_speech_engine("local")["success"] and started == ["google", "local"]
    # The listening disclosure follows the engine.
    api.wake_word_active = False
    api._welcome_claps_only = lambda settings=None: False
    assert api.get_wake_word_status()["disclosure"] == Api.LOCAL_WAKE_DISCLOSURE
    stt.select("google")
    assert api.get_wake_word_status()["disclosure"] == Api.WAKE_DISCLOSURE


def test_name_hints_come_from_this_pcs_apps_and_saved_facts():
    apps = [("Zorblat Studio", "zorblat.exe"), ("Uninstall Zorblat", "x"),
            ("Quillby Help", "y"), ("Paint", "Microsoft.Paint_8wekyb!App"),
            ("Frobnicate", "frob.exe"), ("A" * 60, "z")]
    names = stt.name_hints(apps, used=["frobnicate"],
                           fact_texts=["My friend Ysolde's dog is called Barkley.",
                                       "I always use the dark theme on Monday"])
    assert names == ["Ysolde", "Barkley", "Frobnicate", "Zorblat Studio", "Paint"]
    many = [(f"App number {i}", "a") for i in range(400)]
    assert len(", ".join(stt.name_hints(many))) <= stt.HINT_MAX_CHARS
    assert stt.hint_prompt([]) is None


# Title: a real Memory on a throwaway database
@pytest.fixture
def people_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("MISTAI_DB_PATH", str(tmp_path / "people.db"))
    from core.memory import Memory

    mem = Memory()
    yield mem
    mem.conn.close()


def test_messaged_people_are_hints_for_push_to_talk_only(monkeypatch, capsys, people_memory):
    calls = _fake_engine(monkeypatch, [_segment(" Message Zorblat saying hi.")])
    api = Api.__new__(Api)
    api.memory = people_memory
    monkeypatch.setattr(people_memory, "list_user_facts", lambda: [])
    api._note_messaged("Quillby")
    api._note_messaged("Zorblat")
    given = dict(hints=api._speech_hints, people=api._messaged_people)
    assert stt.transcribe(_NoGoogle(), _stt_clip(), **given) == "Message Zorblat saying hi"
    assert calls[-1]["initial_prompt"] == "Names that may come up: Quillby, Zorblat."
    with pytest.raises(sr.UnknownValueError):            # an answer: strict, and no hints
        calls = _fake_engine(monkeypatch, [_segment(" Zorblat", lp=-0.9)])
        stt.transcribe(_NoGoogle(), _stt_clip(), answer=True, **given)
    assert calls[-1]["initial_prompt"] is None
    # With Google the names are not even read.
    monkeypatch.setattr(stt, "_selected", stt.GOOGLE)
    unread = lambda: pytest.fail("names read for Google")
    rec = SimpleNamespace(recognize_google=lambda audio: "ok")
    assert stt.transcribe(rec, _stt_clip(), hints=unread, people=unread) == "ok"
    out = capsys.readouterr().out
    assert "Zorblat" not in out and "Quillby" not in out


def test_messaged_people_stay_a_short_list_newest_first(people_memory):
    api = Api.__new__(Api)
    api.memory = people_memory
    assert api._messaged_people() == []
    for i in range(30):
        api._note_messaged("Zorblat " + "abcdefghij"[i % 10] * (i // 10 + 1))
    api._note_messaged("zorblat JJJ")                    # again: moved, not doubled
    api._note_messaged("Zo\u00eb")
    assert len(people_memory.messaged_people()) == stt.PEOPLE_MAX      # older ones are deleted
    names = api._messaged_people()
    assert len(names) == stt.PEOPLE_MAX and names[:3] == ["Zo\u00eb", "zorblat JJJ", "Zorblat iii"]
    apps = [f"App number {i}" for i in range(400)]
    fitted = stt.fit_names(names + apps)
    assert fitted[:len(names)] == names and len(", ".join(fitted)) <= stt.HINT_MAX_CHARS


@pytest.mark.parametrize("name", ["", "A", None, "Alex, Sam", "#general", "+1 555 0100", "Yes", "no",
                                  "a b c d", "x" * 40, "Sam\u2026", "Sam: hi", "Monday"])
def test_what_is_not_one_plain_name_is_never_a_hint(name):
    assert stt.person_hint(name) == "" and stt.people_hints([name, "Zorblat"]) == ["Zorblat"]


@pytest.mark.parametrize("segment, speech_s", [
    (_segment(" Tell Zorblat, oh oh.", lp=-0.9), 3.0),   # doubtful words
    (_segment(" Zorblat", ns=0.5), 3.0),                 # doubtful that it was speech
    (_segment(" Message Zorblat"), 0.2),                 # a blip
])
def test_a_hinted_name_in_an_unclear_clip_is_nothing_heard(segment, speech_s):
    assert stt.judge([segment], speech_s, people=["Zorblat"]) == (None, "unclear_name")
    assert stt.judge([segment], speech_s, people=["Quillby"])[0]       # other text: as before


@pytest.mark.parametrize("plain, heard", [
    ([_segment(" Sore blood.")], "Zorblat and Quillby"),     # clear speech without the hints too
    ([_segment(" oh oh", lp=-0.8)], None),                   # only the hints made it a name
    ([], None),
])
def test_text_that_is_only_names_must_be_speech_without_the_hints(monkeypatch, plain, heard):
    _fake_engine(monkeypatch, [])
    prompts = []

    def run(samples, **kw):
        prompts.append(kw["initial_prompt"])
        return iter([_segment(" Zorblat and Quillby.")] if kw["initial_prompt"] else plain), None

    stt.ENGINE._model = SimpleNamespace(transcribe=run)
    people = lambda: ["Zorblat", "Quillby"]
    if heard:
        assert stt.transcribe(_NoGoogle(), _stt_clip(), people=people) == heard
    else:
        with pytest.raises(sr.UnknownValueError):
            stt.transcribe(_NoGoogle(), _stt_clip(), people=people)
    assert len(prompts) == 2 and prompts[1] is None


def test_a_name_inside_another_word_is_not_that_name():
    assert stt.names_in("Open the sample", ["Sam"]) == []
    assert stt.judge([_segment(" Open the sample", lp=-0.9)], 2.0, people=["Sam"])[0]
    assert not stt.only_names("Message Sam", ["Sam"]) and not stt.only_names("and", ["Sam"])


@pytest.mark.parametrize("own", [None, "1"])
def test_the_engine_starts_without_mkl_and_leaves_the_environment_alone(monkeypatch, own):
    names = [name for name, _ in stt.MODEL_START_ENV]
    for name in names:
        monkeypatch.delenv(name, raising=False)
    if own is not None:
        monkeypatch.setenv("CT2_USE_MKL", own)            # the user's own value wins
    seen = {}

    def fake_import():
        seen.update({name: os.environ.get(name) for name in names})   # before ctranslate2 loads
        raise ImportError("stop here")

    monkeypatch.setattr(stt, "_import_faster_whisper", fake_import)
    monkeypatch.setattr(stt, "model_dir", lambda: "model")
    assert not stt.LocalSpeech().load()
    assert seen == {"OMP_WAIT_POLICY": "PASSIVE", "CT2_USE_MKL": own or "0"}
    assert [os.environ.get(name) for name in names] == [None, own]     # nothing left behind


def test_the_build_leaves_pyav_out():
    spec = (Path(__file__).resolve().parents[1] / "MistAI.spec").read_text(encoding="utf-8")
    excludes = spec[spec.index("excludes=["):spec.index("win_no_prefer_redirects")]
    assert "'av'," in excludes


# -- the real base.en model (skipped where it or faster-whisper is missing) ----

# Title: the real engine, loaded once for the noise tests
@pytest.fixture(scope="module")
def real_engine():
    pytest.importorskip("faster_whisper")
    if stt.model_dir() is None:
        pytest.skip("speech model not downloaded")
    engine = stt.LocalSpeech()
    assert engine.load(), engine.error
    return engine


# Title: generated sounds that hold no speech
def _noise(kind, seconds, level):
    import numpy as np

    n = int(16000 * seconds)
    rng = np.random.default_rng(7)
    t = np.arange(n) / 16000
    if kind == "silence":
        out = np.zeros(n)
    elif kind == "hiss":
        out = rng.standard_normal(n) * level
    elif kind == "rumble":
        out = np.cumsum(rng.standard_normal(n))
        out = (out - out.mean()) / np.abs(out).max() * level
    elif kind == "hum":
        out = np.sin(2 * np.pi * 120 * t) * level
    elif kind == "chord":
        out = sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330)) / 3 * level
    else:                                                    # sharp knocks
        out = np.zeros(n)
        for k in range(2000, n - 400, 8000):
            out[k:k + 320] = rng.standard_normal(320) * np.exp(-np.arange(320) / 60) * level
    return out.astype(np.float32)


@pytest.mark.parametrize("kind", ["silence", "hiss", "rumble", "hum", "chord", "knocks"])
@pytest.mark.parametrize("seconds, level", [(0.5, 0.03), (2.0, 0.3), (6.0, 0.003)])
def test_real_model_hears_nothing_in_noise(real_engine, kind, seconds, level):
    for answer in (True, False):
        with pytest.raises(sr.UnknownValueError):
            real_engine.transcribe(_noise(kind, seconds, level), answer=answer,
                                   prompt=stt.hint_prompt(["Yes", "Proceed"]))


@pytest.mark.parametrize("kind", ["silence", "hiss", "chord"])
def test_real_model_hears_no_messaged_name_in_noise(real_engine, monkeypatch, kind):
    monkeypatch.setattr(stt, "ENGINE", real_engine)
    monkeypatch.setattr(stt, "_selected", stt.LOCAL)
    data = (_noise(kind, 4.0, 0.3) * 32767).astype("<i2").tobytes()
    with pytest.raises(sr.UnknownValueError):
        stt.transcribe(_NoGoogle(), sr.AudioData(data, 16000, 2),
                       people=lambda: ["Zorblat", "Quillby", "Ysolde"])


def test_real_model_noise_never_confirms(real_engine, monkeypatch):
    monkeypatch.setattr(stt, "ENGINE", real_engine)
    monkeypatch.setattr(stt, "_selected", stt.LOCAL)
    data = (_noise("hiss", 3.0, 0.2) * 32767).astype("<i2").tobytes()
    try:
        heard = stt.transcribe(_NoGoogle(), sr.AudioData(data, 16000, 2), answer=True)
    except sr.UnknownValueError:
        heard = None
    assert config.strict_confirmation(heard) != "yes"


# ============================================================
# TALKING TO A RUNNING TASK
# ============================================================
# Api THE USER STEPS IN: Talk during a task, and the pause after the user's
# own mouse or keyboard use.

def _task_api(monkeypatch, heard="use the other folder", inline=True):
    """A push-to-talk Api with a task running."""
    api = _ptt_api(monkeypatch, heard=heard, inline=inline)
    api._agent_lock.acquire()
    api._stop_requested = threading.Event()
    api._awaiting_text_answer, api._answer_event = threading.Event(), threading.Event()
    api._answer_lock, api._pending_answer = threading.Lock(), None
    api._agent_generation = 1
    api._task_pause = live_state.TaskPause()
    api.stopped = []
    api.stop_current_task = lambda: api.stopped.append(1) or api._stop_requested.set()
    api.speak = lambda *a, **k: api.events.append("spoke")
    return api


@pytest.mark.parametrize("heard, taken, stopped", [
    ("continue", ("continue", ""), False),
    ("keep going please", ("continue", ""), False),
    ("use the other folder", ("correct", "use the other folder"), False),
    ("don't stop", ("correct", "don't stop"), False),
    ("stop", None, True),
    ("Cancel.", None, True),
])
def test_talk_during_a_task_continues_corrects_or_stops(monkeypatch, capsys, heard, taken, stopped):
    api = _task_api(monkeypatch, heard)
    assert api.push_to_talk() == {"success": True}
    assert bool(api.stopped) is stopped and api._task_pause.take() == taken
    assert not api._task_pause.blocks("input") and not api._ptt_waiting.is_set()
    assert api.asked == []                              # never a second task
    assert _states(api)[-1] == 'handleListenState("idle","")'
    if len(heard.split()) > 2:
        assert heard not in capsys.readouterr().out     # labels and counts only


def test_nothing_heard_lets_the_task_go_on(monkeypatch):
    api = _task_api(monkeypatch, None)
    assert api.push_to_talk() == {"success": True}
    assert not api._task_pause.blocks("input") and api._task_pause.take() is None and not api.stopped


def test_the_task_waits_while_the_user_talks(monkeypatch):
    api = _task_api(monkeypatch)
    seen = []
    api._listen_once = lambda **k: seen.append(api._task_pause.has("talk")) or "continue"
    api.push_to_talk()
    assert seen == [True] and api._task_pause.take() == ("continue", "")


def test_words_for_a_task_that_ended_are_not_used(monkeypatch):
    api = _task_api(monkeypatch)

    def listen(**_k):
        api._agent_generation += 1
        return "use the other folder"

    api._listen_once = listen
    api.push_to_talk()
    assert api._task_pause.take() is None and api.asked == []
    assert Api.TASK_ENDED_NOTE in _states(api)[-1]


def test_a_failing_listen_never_leaves_the_task_paused(monkeypatch):
    api = _task_api(monkeypatch)

    def boom(**_k):
        raise OSError("mic")

    api._listen_once = boom
    api.push_to_talk()
    assert not api._task_pause.blocks("input") and not api._ptt_waiting.is_set()


def _paused(api, act, need="input"):
    """_pause_for_user on this thread while ``act`` runs on another."""
    api._task_pause.request(need)
    t = threading.Thread(target=act, daemon=True)
    t.start()
    said = api._pause_for_user("text", need)
    assert not api._task_pause.waiting
    t.join(5)
    return said


def _type_when_asked(api, text):
    def act():
        assert api._awaiting_text_answer.wait(5)
        with api._answer_lock:
            api._pending_answer = text
            api._answer_event.set()
    return act


@pytest.mark.parametrize("typed, taken, stopped", [
    ("continue", ("continue", ""), False), ("save it as a pdf", ("correct", "save it as a pdf"), False),
    ("stop", None, True)])
def test_a_pause_takes_a_typed_answer(monkeypatch, typed, taken, stopped):
    api = _task_api(monkeypatch, inline=False)
    assert _paused(api, _type_when_asked(api, typed)) == taken
    assert bool(api.stopped) is stopped
    assert not api._awaiting_text_answer.is_set()
    asked = [e for e in api.events if e.startswith("showAskUserPrompt(")]
    assert len(asked) == 1 and "Paused" in asked[0] and "closeAskPrompt()" in api.events


def test_a_pause_takes_a_spoken_answer_and_never_calls_it_a_yes(monkeypatch):
    api = _task_api(monkeypatch, heard="yes", inline=False)
    api._question_open = True                           # the pause's own prompt

    def talk():
        assert api._awaiting_text_answer.wait(5)
        assert api.push_to_talk() == {"success": True}

    assert _paused(api, talk) == ("correct", "yes")


def test_a_question_is_not_answered_by_talk_because_the_user_used_the_mouse(monkeypatch):
    """Input was only noted (a browser task went on): the open question is a
    real one, not the pause's prompt."""
    api = _task_api(monkeypatch)
    api._task_pause.request("input")
    api._question_open = True
    assert api.push_to_talk()["message"] == api._PTT_QUESTION_OPEN
    assert not api._task_pause.has("talk")


def test_the_pause_says_what_the_user_is_using(monkeypatch):
    api = _task_api(monkeypatch, inline=False)
    assert _paused(api, _type_when_asked(api, "continue"), "browser") == ("continue", "")
    asked = [e for e in api.events if e.startswith("showAskUserPrompt(")]
    assert len(asked) == 1 and "using Mist's browser" in asked[0].replace("\\", "")


def test_a_step_the_user_does_not_disturb_never_waits(monkeypatch):
    api = _task_api(monkeypatch, inline=False)
    api._task_pause.request("input")
    for need in ("", "browser"):
        assert api._pause_for_user("text", need) is None
    assert not [e for e in api.events if "Prompt(" in e]
    api.tts = SimpleNamespace(speaking=False)
    assert not api._mist_is_talking_or_listening()      # "Still working" is true
    api._task_pause.request("talk")
    assert api._mist_is_talking_or_listening()


def test_a_pause_ends_at_a_stop_and_after_its_limit(monkeypatch):
    api = _task_api(monkeypatch, inline=False)
    assert _paused(api, lambda: api.stop_current_task()) is None
    api = _task_api(monkeypatch, inline=False)
    api.PAUSE_LIMIT_S = 0
    assert _paused(api, lambda: None) is None and api.stopped


@pytest.mark.parametrize("open_flag", ["_listen_waiting", "_ptt_waiting", "_awaiting_text_answer"])
def test_answering_mist_is_not_taking_over(monkeypatch, open_flag):
    monkeypatch.delenv("MISTAI_UNATTENDED", raising=False)
    monkeypatch.delenv("MISTAI_INPUT_PAUSE", raising=False)
    api = _task_api(monkeypatch)
    api._task_pause.counts_input = lambda moving=False: True
    assert api._input_counts()
    getattr(api, open_flag).set()
    assert not api._input_counts()
    getattr(api, open_flag).clear()
    api._question_open = True
    assert not api._input_counts()


def test_esc_twice_stops_only_a_running_task(monkeypatch):
    api = _task_api(monkeypatch)
    api._stop_from_escape()
    api._stop_from_escape()                             # already stopping
    assert api.stopped == [1]
    api = _task_api(monkeypatch)
    api._agent_lock.release()
    api._stop_from_escape()
    assert api.stopped == []


def test_the_watch_runs_from_a_tasks_start_to_its_end(monkeypatch):
    log = []

    class Watch:
        def __init__(self, **k):
            self.k = k

        def start(self):
            log.append("start")

        def stop(self):
            log.append("stop")

    monkeypatch.setattr(live_state, "InputWatch", Watch)
    api = _task_api(monkeypatch)
    api._task_pause.resolve("old words")
    api._start_stepping_in()
    assert api._task_pause.take() is None and api._task_corrections == []
    api._stop_stepping_in()
    api._stop_stepping_in()
    assert log == ["start", "stop"]


@needs_node
def test_the_pause_prompt_closes_when_answered_by_voice(tmp_path):
    r = _run_page(tmp_path, actions=[
        {"busy": True}, {"js": "showAskUserPrompt('Paused')"},
        {"js": "closeAskPrompt(); closeAskPrompt(); "
               "document.getElementById('mist-status-text').textContent ="
               " String(inp.dataset.answering) + '|' + inp.placeholder + '|' + busy"}])
    assert r["actions"][-1]["errors"] == []
    assert r["actions"][-1]["text"] == "false|Tell MistAI what to do...|true"


# ============================================================
# HEY MIST
# ============================================================
# core/hey_mist.py on the listening loop's own microphone. The detector is a
# stand-in that fires at a chosen chunk; the sound counts up, so a test can see
# that nothing between the wake and the command was lost.

class _HeyDetector:
    threshold, fired_score = 0.5, 0.8765

    def __init__(self, *fire_at):
        self.fire_at, self.fed = set(fire_at), 0

    def feed(self, chunk, width, rate, now=None):
        self.fed += 1
        return self.fed in self.fire_at


class _HeyRec:
    """Push-to-talk's recognizer: reads 40 chunks, then hears ``text``."""

    pause_threshold = non_speaking_duration = 0.5
    energy_threshold = 300

    def __init__(self, text):
        self.text, self.clips = text, []

    def listen(self, src, timeout=None, phrase_time_limit=None):
        self.clips.append(b"".join(src.stream.read(src.CHUNK) for _ in range(40)))
        if self.text is None:
            raise sr.WaitTimeoutError("nothing said")
        return object()

    def recognize_google(self, _audio):
        return self.text


def _hey_api(monkeypatch, text="open notepad", fire_at=(20,), saved=None, data=None,
             transcripts=()):
    import numpy as np

    if data is None:
        data = np.arange(1, 1024 * 400, dtype=np.int64).astype("<i2").tobytes()
    api = _clap_loop_api(monkeypatch, _room(0.1, 1), saved=saved, transcripts=transcripts)
    api.microphone = _ClapMic(data)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: threading.Event().wait(min(s, 0.01)))
    if saved is None:
        api._wake_enabled.clear()
    api._ptt_waiting, api._listen_waiting = threading.Event(), threading.Event()
    api._awaiting_text_answer = threading.Event()
    api._hey_mist_on, api._hey_mist_model = True, _HeyDetector(*fire_at)
    api.ptt_recognizer = _HeyRec(text)
    api.events, api.asked, api.turn_over = [], [], threading.Event()
    api._notify_js = api.events.append

    def ask(message, model=None, gender=None, input_mode="text"):
        api.asked.append((message, input_mode))
        return {"success": True}

    api.ask_mistai = ask
    real_turn = api._ptt_turn

    def turn(woken=False):
        try:
            real_turn(woken=woken)
        finally:
            api._wake_shutdown.set()
            api.turn_over.set()

    api._ptt_turn = turn
    return api


def test_hey_mist_is_one_talk_turn_on_the_same_open_microphone(monkeypatch):
    sounds = []
    monkeypatch.setattr(api_mod.hey_mist, "play_sound", sounds.append)
    api = _hey_api(monkeypatch)
    api._google_wake_loop()
    assert api.turn_over.wait(5)
    assert sounds == ["wake"] and api.asked == [("open notepad", "voice")]
    assert _states(api)[:2] == ['handleListenState("waiting","")', 'handleListenState("listening","")']
    assert api.microphone.opened == 1                       # handed over, never opened twice
    clip, = api.ptt_recognizer.clips                        # one listen: no follow-up
    whole = api.microphone.source.data
    at = whole.index(clip[:4096])
    assert whole[at:at + len(clip)] == clip                 # nothing lost in the handover
    assert at < 20 * 2048                                   # and it starts just before the wake
    assert not api._mic_lock.locked() and not api._conversation_lock.locked()
    assert not api._ptt_waiting.is_set() and "_hey_mist_chunks" not in api.__dict__


@pytest.mark.parametrize("text", [None, "", "Mist.", "Hey Mist", "missed"])
def test_hey_mist_with_nothing_after_it_ends_quietly(monkeypatch, text):
    api = _hey_api(monkeypatch, text=text)
    api._google_wake_loop()
    assert api.turn_over.wait(5)
    assert api.asked == [] and _states(api)[-1] == 'handleListenState("idle","")'
    assert not any("handleVoiceTurn" in e or "catch" in e for e in api.events)


@pytest.mark.parametrize("block", ["speaking", "task", "conversation", "question", "_ptt_waiting",
                                   "_listen_waiting", "_awaiting_text_answer"])
def test_hey_mist_leaves_the_microphone_closed(monkeypatch, block):
    api = _hey_api(monkeypatch, fire_at=(1,))
    if block == "speaking":
        api.tts.speaking = True
    elif block == "task":
        api._agent_lock.acquire()
    elif block == "conversation":
        api._conversation_lock.acquire()
    elif block == "question":
        api._question_open = 1
    else:
        getattr(api, block).set()
    for _ in range(3):
        api._hey_mist_pass(api._hey_mist_model, None, None, {}, False)
    assert api.microphone.opened == 0 and not api._mic_lock.locked() and api.asked == []


def test_hey_mist_closes_the_microphone_when_mist_starts_talking(monkeypatch):
    api = _hey_api(monkeypatch, fire_at=())
    det = api._hey_mist_model
    feed = det.feed

    def talk_soon(*a, **k):
        api.tts.speaking = det.fed >= 4
        return feed(*a, **k)

    det.feed = talk_soon
    api._hey_mist_pass(det, None, None, {}, False)
    assert det.fed == 5 and api.microphone.stream is None and not api._mic_lock.locked()


def test_hey_mist_claps_and_the_phrase_share_one_open_microphone(monkeypatch):
    api = _hey_api(monkeypatch, fire_at=(), saved={}, data=_pcm(_double(sec=8.0)),
                   transcripts=["i'm home"])
    api._welcome_trigger = lambda source, kind="preset", heard_at=None: api.triggered.append(source)
    from core.tts import WakeCalibration

    cal = WakeCalibration()
    cal.calibrated(300, api_mod.time.monotonic())
    api._hey_mist_pass(api._hey_mist_model, api_mod.sr.Recognizer(), cal,
                       {"detector": None, "meter": None}, False)
    for t in [t for t in threading.enumerate() if t.name == "WakeClip"]:
        t.join(5)
    assert sorted(set(api.triggered)) == ["clap", "wake"]
    assert api.microphone.opened == 1 and api._hey_mist_model.fed > 100


def test_hey_mist_alone_sends_no_clip_anywhere(monkeypatch):
    api = _hey_api(monkeypatch, fire_at=(), data=_pcm(_speech(4.0, 6000)))
    api._hey_mist_pass(api._hey_mist_model, api_mod.sr.Recognizer(), None,
                       {"detector": None, "meter": None}, False)
    assert api._hey_mist_model.fed > 100 and api.sent == [] and api.triggered == []


class _EscKeys:
    """live_state.InputWatch's stand-in: esc() is Esc pressed twice."""

    made = []

    def __init__(self, on_input, on_stop, counts, keys_only=False):
        assert keys_only and not counts(False)
        self.esc, self.log = on_stop, []
        self.made.append(self)

    def start(self):
        self.log.append("start")

    def stop(self):
        self.log.append("stop")


def _esc_api(monkeypatch, **k):
    monkeypatch.setattr(_EscKeys, "made", [])
    monkeypatch.setattr(live_state, "InputWatch", _EscKeys)
    api = _hey_api(monkeypatch, **k)
    api.cut = []
    api.tts.interrupt = lambda: api.cut.append("speech")
    monkeypatch.setattr(api_mod.hey_mist, "stop_sound", lambda: api.cut.append("chime"))
    return api


def _back_to_waiting(api):
    """Nothing was sent or shown, the orb is idle and the mic is free again."""
    assert api.turn_over.wait(5)
    keys, = _EscKeys.made
    assert keys.log == ["start", "stop"] and api.cut == ["chime", "speech"]
    assert api.asked == [] and _states(api)[-1] == 'handleListenState("idle","")'
    assert not any("handleVoiceTurn" in e or "handleSystemNote" in e for e in api.events)
    assert not api._ptt_stop_event().is_set() and "_hey_mist_chunks" not in api.__dict__
    assert api._hey_mist_cancel is None and not api._hey_mist_must_wait()
    keys.esc()                                              # late presses: nothing left to cancel
    assert not api._ptt_stop_event().is_set() and api.cut == ["chime", "speech"]


def test_esc_twice_while_it_listens_cancels_the_wake(monkeypatch):
    api = _esc_api(monkeypatch)
    rec, listen = api.ptt_recognizer, api.ptt_recognizer.listen
    rec.recognize_google = lambda _a: pytest.fail("a cancelled clip was read")

    def talk(src, **k):
        rec.heard_speech = True                             # words were already said
        _EscKeys.made[0].esc()
        assert src.stream.read(src.CHUNK) == b""            # the listen ends within a chunk
        return listen(src, **k)

    rec.listen = talk
    api._google_wake_loop()
    _back_to_waiting(api)


def test_esc_twice_before_the_turn_starts_opens_no_listen(monkeypatch):
    api = _esc_api(monkeypatch)
    monkeypatch.setattr(api_mod.hey_mist, "play_sound", lambda name: _EscKeys.made[0].esc())
    api._google_wake_loop()
    _back_to_waiting(api)
    assert api.ptt_recognizer.clips == []


def test_esc_twice_during_transcription_does_not_wait_for_the_words(monkeypatch):
    api = _esc_api(monkeypatch)
    go, read = threading.Event(), threading.Event()

    def slow(_audio):
        _EscKeys.made[0].esc()
        assert go.wait(5)
        read.set()
        return "sir, delete everything"

    api.ptt_recognizer.recognize_google = slow
    api._detect_gender_address = lambda text: pytest.fail("cancelled words were used")
    api._google_wake_loop()
    _back_to_waiting(api)                                   # while the engine still works
    assert not read.is_set()
    go.set()
    assert read.wait(5) and api.asked == []


def test_a_cancelled_wake_can_be_followed_by_another(monkeypatch):
    api = _esc_api(monkeypatch, fire_at=(20, 60))
    rec, listen, turns = api.ptt_recognizer, api.ptt_recognizer.listen, []

    def turn(woken=False):
        try:
            Api._ptt_turn(api, woken=woken)
        finally:
            turns.append(1)
            if len(turns) == 2:
                api._wake_shutdown.set()
                api.turn_over.set()

    def talk(src, **k):
        if not turns:
            _EscKeys.made[0].esc()
        return listen(src, **k)

    api._ptt_turn, rec.listen = turn, talk
    api._google_wake_loop()
    assert api.turn_over.wait(5)
    assert api.asked == [("open notepad", "voice")] and len(_EscKeys.made) == 2


def test_esc_is_watched_only_until_the_words_are_handed_on(monkeypatch):
    api = _esc_api(monkeypatch)
    ask = api.ask_mistai

    def sent(*a, **k):
        assert _EscKeys.made[0].log == ["start", "stop"]
        _EscKeys.made[0].esc()                              # a request now: its task has its own
        return ask(*a, **k)

    api.ask_mistai = sent
    api._google_wake_loop()
    assert api.turn_over.wait(5)
    assert api.asked == [("open notepad", "voice")] and api.cut == []


def test_a_failed_transcription_after_a_wake_ends_as_before(monkeypatch):
    api = _esc_api(monkeypatch)

    def broken(_audio):
        raise sr.UnknownValueError

    api.ptt_recognizer.recognize_google = broken
    api._google_wake_loop()
    assert api.turn_over.wait(5)
    assert api.asked == [] and api.cut == []
    assert _states(api)[-1] == 'handleListenState("idle","")'


def test_esc_twice_on_a_wake_leaves_the_watched_window(monkeypatch):
    api = _esc_api(monkeypatch)
    api._current_watch = lambda: pytest.fail("the watch was looked up")
    api._hey_mist_cancel = threading.Event()
    api._escape_stops_watch()                               # its presses, seen first
    api._escape_cancels_wake()
    api._hey_mist_over()
    api._escape_stops_watch()                               # its presses, seen after


def test_a_wake_logs_its_score_and_threshold_and_no_words(monkeypatch, capsys):
    api = _hey_api(monkeypatch)
    api._google_wake_loop()
    assert api.turn_over.wait(5)
    out = capsys.readouterr().out
    assert "[HeyMist] heard (score 0.876, threshold 0.500)" in out
    assert "notepad" not in out


def test_the_detector_keeps_the_score_that_fired():
    from core.hey_mist import Detector

    det = Detector()
    scores = iter([0.3, 0.7])
    det.step = lambda samples: next(scores)
    assert det.feed(b"\0\0" * 1280, 2, 16000) is False and det.fired_score == 0.0
    assert det.feed(b"\0\0" * 1280, 2, 16000) is True and det.fired_score == 0.7


def test_a_cut_chime_stops_and_one_not_started_yet_never_does(monkeypatch):
    import importlib.util

    from core import hey_mist

    spec = importlib.util.spec_from_file_location("hey_mist_sounds", hey_mist.__file__)
    own = importlib.util.module_from_spec(spec)             # conftest stubs the shared one
    spec.loader.exec_module(own)
    played, threads = [], []
    monkeypatch.setattr(own, "_play_wav", lambda data, flags=0: played.append(data))
    monkeypatch.setattr(own, "threading", SimpleNamespace(
        Thread=lambda target, **k: SimpleNamespace(start=lambda: threads.append(target))))
    own.play_sound("wake")
    own.stop_sound()
    threads.pop()()
    assert played == [None]
    own.play_sound("wake")
    threads.pop()()
    assert played == [None, own.sound_wav("wake")]


def test_hey_mist_is_off_until_turned_on_and_is_remembered(monkeypatch):
    rows, started = {}, []
    api = Api.__new__(Api)
    api._wake_lock = threading.Lock()
    api.memory = SimpleNamespace(get_profile=lambda k, d=None: rows.get(k, d),
                                 set_profile=rows.__setitem__)
    api._start_wake_worker = lambda: started.append(1)
    monkeypatch.setattr(api_mod.hey_mist, "Detector", _HeyDetector)
    assert api.start_hey_mist_if_enabled() is False and started == []
    assert api.get_hey_mist() == {"on": False}
    assert api.set_hey_mist(True) == {"success": True, "on": True, "error": ""}
    assert rows == {"hey_mist": "1"} and started == [1] and api.get_hey_mist()["on"] is True
    api._hey_mist_on = False                                # the next launch
    assert api.start_hey_mist_if_enabled() is True and len(started) == 2
    assert api.set_hey_mist(False)["on"] is False and rows == {"hey_mist": "0"}


def test_hey_mist_without_its_model_stays_off_and_says_so(monkeypatch):
    def broken():
        raise FileNotFoundError

    rows = {}
    api = Api.__new__(Api)
    api._wake_lock = threading.Lock()
    api.memory = SimpleNamespace(set_profile=rows.__setitem__)
    monkeypatch.setattr(api_mod.hey_mist, "Detector", broken)
    r = api.set_hey_mist(True)
    assert r == {"success": False, "on": False, "error": api_mod.hey_mist.UNAVAILABLE_MESSAGE}
    assert rows == {} and api.get_hey_mist() == {"on": False}


@pytest.mark.parametrize("heard,command", [
    ("Hey Mist, open notepad", "open notepad"), ("Missed what time is it?", "what time is it?"),
    ("mist. stop", "stop"), ("Open the mist folder", "Open the mist folder"),
    ("mister smith called", "mister smith called"), ("hey there", "hey there")])
def test_what_is_left_of_the_wake_word_is_not_part_of_the_command(heard, command):
    from core.hey_mist import without_wake_word

    assert without_wake_word(heard) == command


def test_only_mistais_own_wake_word_is_shipped():
    from pathlib import Path

    from core import hey_mist

    folder = Path(hey_mist.model_dir())
    assert {p.name for p in folder.iterdir()} == set(hey_mist.MODEL_FILES) | {"NOTICE.txt"}
    spec = (folder.parent / "MistAI.spec").read_text(encoding="utf-8")
    assert "jarvis" not in spec and "'openwakeword'" not in spec


def test_the_real_detector_stays_silent_on_quiet_noise_and_speech_like_sound():
    from core.hey_mist import THRESHOLD, Detector

    assert THRESHOLD == 0.5
    det = Detector()
    pcm = _pcm(_room(2.0, 30) + _speech(2.0, 6000))
    assert not any(det.feed(pcm[i:i + 2048], 2, CLAP_RATE) for i in range(0, len(pcm), 2048))


@pytest.mark.parametrize("rate", [44100, 48000, 16000])
def test_the_resampler_keeps_the_voice_and_drops_what_would_fold_into_it(rate):
    import numpy as np

    from core.hey_mist import To16k

    def level(hz):
        x = (8000 * np.sin(2 * np.pi * hz * np.arange(rate * 2) / rate)).astype(np.int16)
        r = To16k(rate)
        out = np.concatenate([r.feed(x[i:i + 1000]) for i in range(0, len(x), 1000)])
        assert abs(len(out) - 32000) <= 1
        return float(np.sqrt(np.mean(out[1000:-1000].astype(float) ** 2)))

    assert level(1000) == pytest.approx(8000 / 2 ** 0.5, rel=0.03)
    if rate != 16000:
        assert level(12000) < 60


def test_short_sounds_are_valid_and_short():
    import io
    import wave

    from core.hey_mist import SOUNDS, sound_wav

    for name in SOUNDS:
        with wave.open(io.BytesIO(sound_wav(name))) as f:
            assert 0.1 < f.getnframes() / f.getframerate() < 0.25


def test_the_loops_listen_ends_when_mist_talks(monkeypatch):
    api = _clap_loop_api(monkeypatch, _room(1.0, 30))
    with api.microphone as src:
        talk = api._yield_to_talk(src, SimpleNamespace(energy_threshold=300))
        assert talk.read(1024) and not talk.stopped
        api.tts.speaking = True
        assert talk.read(1024) == b"" and talk.stopped


@needs_node
def test_the_page_shows_and_switches_hey_mist(tmp_path):
    r = _run_page(tmp_path, actions=[
        {"js": "showHeyMist(true)"},
        {"js": "showHeyMist(false)"}])
    assert r["actions"][0]["errors"] == [] and r["actions"][0]["text"] == 'Ready: say "Hey Mist"'
    assert r["actions"][1]["text"] == "Ready"
