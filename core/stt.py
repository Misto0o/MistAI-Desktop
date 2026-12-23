"""
core/stt.py -- speech to text for every listen (push-to-talk, the wake phrase,
voice confirmations and questions).

Two engines, chosen in Settings > Speech (user_profile "speech_engine"):
  local   faster-whisper base.en on this PC (the default). Audio never leaves it.
  google  SpeechRecognition's Google web call, used only when the user picks it.

There is no fallback between them: when the local engine cannot load, listening
fails with LocalUnavailable and the user is asked to switch. Anything that is
not clearly speech raises sr.UnknownValueError, the same "nothing heard" the
Google call raises, so confirmations fail closed.

PyAV (only used by faster-whisper to decode audio FILES; MistAI passes samples)
is stubbed out and never bundled. Logs carry counts and labels only, never
what was said or the name hints.
"""

import os
import re
import sys
import threading
import time
import types

import speech_recognition as sr

from .config import confirmation_answer

# ============================================================
# ENGINE CHOICE
# ============================================================

LOCAL, GOOGLE = "local", "google"
PROFILE_KEY = "speech_engine"
UNAVAILABLE_MESSAGE = ("Speech on this PC couldn't load, so I can't hear you. "
                       "Switch to Google in Settings > Speech.")

_selected = LOCAL


class LocalUnavailable(Exception):
    """The on-PC engine is selected and cannot load."""


# Title: a saved or page value as an engine id
def normalize_engine(value):
    """Google only when it says exactly that; anything else is the on-PC engine."""
    return GOOGLE if str(value or "").strip().lower() == GOOGLE else LOCAL


# Title: choose the engine every later listen uses
def select(value):
    global _selected
    _selected = normalize_engine(value)
    return _selected


# Title: the engine in use
def selected():
    return _selected


# ============================================================
# MODEL FILES
# ============================================================

MODEL_FOLDER = "MistAI_STTModel"
MODEL_NAME = "faster-whisper-base.en"


# Title: where the base.en model files are
def model_dir():
    """The bundled folder (the exe's unpack folder, else the repository), else
    ~/MistAI/models. None when neither holds a model."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    for path in (os.path.join(base, MODEL_FOLDER, MODEL_NAME),
                 os.path.join(os.path.expanduser("~"), "MistAI", "models", MODEL_NAME)):
        if os.path.isfile(os.path.join(path, "model.bin")):
            return path
    return None


# Title: import faster-whisper without PyAV
def _import_faster_whisper():
    """(WhisperModel, VadOptions, get_speech_timestamps). faster_whisper imports
    av at import time; an empty stand-in is in place only for that import."""
    stubbed = "av" not in sys.modules
    if stubbed:
        sys.modules["av"] = types.ModuleType("av")
    try:
        from faster_whisper import WhisperModel
        from faster_whisper.vad import VadOptions, get_speech_timestamps
    finally:
        if stubbed:
            sys.modules.pop("av", None)
    return WhisperModel, VadOptions, get_speech_timestamps


# ============================================================
# WHAT COUNTS AS HEARD
# ============================================================
# Whisper can make words up from noise ("you", "Okay."), so three independent
# checks must pass: the voice activity detector found speech, and the model's
# own scores look like speech. Measured on base.en (2026-12-22): generated
# noise, hum, tones, claps and music have 0 s of detected speech; made-up words
# score avg_logprob -1.0 to -1.5 with no_speech_prob about 0.6; reversed speech
# and mixed voices score -0.75 to -1.4; real clips -0.10 to -0.59 with
# no_speech_prob under 0.1.
#
# An ANSWER (a confirmation or ask_user listen) that is not a plain no could be
# taken as consent, or as a new request, so it must pass the stricter bar.

MIN_SPEECH_S = 0.15
MIN_LOGPROB = -1.0
MAX_NO_SPEECH = 0.6
MAX_COMPRESSION = 2.4
ANSWER_MIN_SPEECH_S = 0.25
ANSWER_MIN_LOGPROB = -0.7
ANSWER_MAX_NO_SPEECH = 0.35
HINT_LEAD = "Names that may come up:"


# Title: decide what, if anything, was really said
def judge(segments, speech_s, answer=False):
    """(text, None) or (None, reason label). ``segments``: the model's segments
    (text, avg_logprob, no_speech_prob, compression_ratio); ``speech_s``: the
    seconds the voice activity detector found. ``answer``: the text answers a
    question of Mist's."""
    if speech_s < MIN_SPEECH_S:
        return None, "no_speech"
    kept = [s for s in segments
            if s.avg_logprob >= MIN_LOGPROB and s.no_speech_prob <= MAX_NO_SPEECH
            and s.compression_ratio <= MAX_COMPRESSION]
    if answer:
        # A plain no may be unsure (refusing is safe). Everything else needs
        # every segment to be clear: a doubtful one is never dropped, since what
        # it said could turn the rest into a yes.
        whole = _tidy(" ".join(s.text.strip() for s in segments))
        if whole and confirmation_answer(whole) == "no":
            return whole, None
        clear = (speech_s >= ANSWER_MIN_SPEECH_S and len(kept) == len(segments)
                 and all(s.avg_logprob >= ANSWER_MIN_LOGPROB
                         and s.no_speech_prob <= ANSWER_MAX_NO_SPEECH for s in segments))
        if not clear:
            return None, "low_confidence"
    text = _tidy(" ".join(s.text.strip() for s in kept))
    if not re.search(r"\w", text) or HINT_LEAD.lower() in text.lower():
        return None, "low_confidence"
    return text, None


# Title: match the plain style Google returned
def _tidy(text):
    """Spaces collapsed, no closing . ! or , (a question mark stays)."""
    return " ".join(str(text or "").split()).rstrip(".!, ")


# ============================================================
# THE LOCAL ENGINE
# ============================================================

SAMPLE_RATE = 16000
CPU_THREADS = 4
EDGE_PAD_S = 0.3        # silence around a clip: an abrupt start or end costs words

# Read by the engine's native code, so set only while the model starts (programs
# MistAI launches must not inherit them); a value already set wins.
#   OMP_WAIT_POLICY  idle model threads sleep instead of spinning (about a
#                    fifth less CPU per clip)
#   CT2_USE_MKL      Intel's maths library committed about 1 GB when the model
#                    loaded; without it the engine hears the same, as fast
MODEL_START_ENV = (("OMP_WAIT_POLICY", "PASSIVE"), ("CT2_USE_MKL", "0"))


# Title: a recorded clip as the model's samples
def to_samples(audio):
    """sr.AudioData -> float32 mono at 16 kHz, EDGE_PAD_S of silence each side."""
    import numpy as np

    raw = audio.get_raw_data(convert_rate=SAMPLE_RATE, convert_width=2)
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    return np.pad(samples, int(SAMPLE_RATE * EDGE_PAD_S))


class LocalSpeech:
    """faster-whisper base.en, loaded once and used by one caller at a time."""

    # Title: nothing is loaded until preload() or the first clip
    def __init__(self):
        self._load_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._model = None
        self.error = None           # exception type name after a failed load

    # Title: has a load been tried and failed
    @property
    def failed(self):
        return self._model is None and self.error is not None

    # Title: is the model in memory
    @property
    def ready(self):
        return self._model is not None

    # Title: load in the background so nothing waits for it
    def preload(self, on_failed=None):
        def run():
            if not self.load() and on_failed is not None:
                on_failed()

        threading.Thread(target=run, daemon=True, name="SpeechModelLoad").start()

    # Title: forget a failed load so it is tried again
    def retry(self):
        if self._model is None:
            self.error = None

    # Title: load the model once; later callers wait for it
    def load(self):
        """True when the model is ready. A failure is kept (not retried until
        retry()). Never raises."""
        with self._load_lock:
            if self._model is not None:
                return True
            if self.error is not None:
                return False
            t0 = time.monotonic()
            try:
                self._model = self._create()
            except Exception as e:
                self.error = type(e).__name__
                print(f"[STT] on-PC engine failed to load ({self.error})")
                return False
            print(f"[STT] on-PC engine ready in {time.monotonic() - t0:.1f}s")
            return True

    # Title: build the model from the files on disk
    def _create(self):
        path = model_dir()
        if path is None:
            raise FileNotFoundError("speech model files are missing")
        added = [name for name, _ in MODEL_START_ENV if name not in os.environ]
        os.environ.update({name: value for name, value in MODEL_START_ENV if name in added})
        try:
            WhisperModel, self._vad_options, self._vad = _import_faster_whisper()
            model = WhisperModel(path, device="cpu", compute_type="int8",
                                 cpu_threads=CPU_THREADS, local_files_only=True)
            import numpy as np

            silence = np.zeros(SAMPLE_RATE, np.float32)
            self._vad(silence, self._vad_options(speech_pad_ms=0))   # loads the detector too
            list(model.transcribe(silence, language="en", without_timestamps=True)[0])
        finally:
            for name in added:
                os.environ.pop(name, None)
        return model

    # Title: seconds of speech the voice activity detector finds
    def speech_seconds(self, samples):
        found = self._vad(samples, self._vad_options(speech_pad_ms=0))
        return sum(t["end"] - t["start"] for t in found) / SAMPLE_RATE

    # Title: the words in a clip, or "nothing heard"
    def transcribe(self, samples, answer=False, prompt=None):
        """Raises LocalUnavailable, or sr.UnknownValueError when judge() finds
        nothing trustworthy. An answer is decoded without name hints."""
        if not self.load():
            raise LocalUnavailable(self.error or "not loaded")
        with self._run_lock:
            speech = self.speech_seconds(samples)
            segments = []
            if speech >= MIN_SPEECH_S:          # noise never reaches the model
                segments = list(self._model.transcribe(
                    samples, language="en", beam_size=5, temperature=0.0,
                    initial_prompt=None if answer else prompt,
                    without_timestamps=True, condition_on_previous_text=False)[0])
        text, reason = judge(segments, speech, answer)
        if text is None:
            print(f"[STT] nothing heard (reason={reason}, speech={speech:.2f}s)")
            raise sr.UnknownValueError()
        return text


ENGINE = LocalSpeech()


# Title: one clip through whichever engine is selected
def transcribe(rec, audio, answer=False, hints=None):
    """Text for a recorded clip. ``hints``: a callable returning names, only
    used by the on-PC engine. Raises like recognize_google, plus
    LocalUnavailable."""
    if selected() == GOOGLE:
        return rec.recognize_google(audio)
    names = None
    if hints is not None and not answer:
        try:
            names = hints()
        except Exception as e:
            print(f"[STT] name hints unavailable ({type(e).__name__})")
    return ENGINE.transcribe(to_samples(audio), answer, hint_prompt(names))


# ============================================================
# NAME HINTS
# ============================================================
# Built at run time from this PC's apps and the user's saved facts, so the
# model can spell names it would otherwise mishear. Nothing is hardcoded about
# any app or person.

HINT_MAX_CHARS = 600            # about 160 tokens; the model keeps at most ~220
HINT_NAME_MAX = 30
_NOT_AN_APP_RX = re.compile(
    r"\b(uninstall|help|documentation|docs|manual|manuals|readme|release notes|"
    r"license|website|web site|on the web|reference|samples?|tutorials?|repair|"
    r"setup|updater?|installer|diagnostics?|report)\b", re.I)
# Capitalized words that start sentences or are not names.
_NOT_A_NAME = frozenset(
    "i i'm i've i'd my mine me the a an he she they his her their our we you your "
    "it its this that these those is are was were be am and or but if when where "
    "what who how why there here also only always never please use call named name "
    "friend boss mom dad mother father sister brother wife husband partner son "
    "daughter teacher manager coworker contact favorite favourite on in at for to "
    "from with of not no yes do does don't can will would should every each some "
    "monday tuesday wednesday thursday friday saturday sunday january february "
    "march april may june july august september october november december".split())


# Title: names mentioned in the user's saved facts
def fact_names(texts):
    """Capitalized words that are not ordinary sentence words, in first-seen
    order."""
    out = []
    for text in texts or ():
        for word in re.findall(r"\b[A-Z][A-Za-z'’-]{1,%d}\b" % (HINT_NAME_MAX - 1), str(text)):
            word = re.sub(r"['’]s$", "", word)
            if word.lower() not in _NOT_A_NAME and word not in out:
                out.append(word)
    return out


# Title: the names to hand the model, most useful first
def name_hints(entries=(), used=(), fact_texts=()):
    """Contact and fact names, then the apps the user opens, then the other
    installed apps (ones that ship with Windows last: the model knows those
    words). ``entries``: Start-apps (name, app id); ``used``: app names by use.
    Cut to HINT_MAX_CHARS."""
    apps = [(str(n).strip(), str(a)) for n, a in entries or ()]
    apps = [(n, a) for n, a in apps
            if 1 < len(n) <= HINT_NAME_MAX and not _NOT_AN_APP_RX.search(n)]
    rank = {str(u).strip().lower(): i for i, u in enumerate(used or ())}
    apps.sort(key=lambda p: (rank.get(p[0].lower(), len(rank)),
                             p[1].lower().startswith(("microsoft.", "windows.", "{")),
                             len(p[0].split()), len(p[0]), p[0].lower()))
    out, seen, size = [], set(), 0
    for name in fact_names(fact_texts) + [n for n, _ in apps]:
        if name.lower() in seen:
            continue
        if size + len(name) + 2 > HINT_MAX_CHARS:
            break
        seen.add(name.lower())
        out.append(name)
        size += len(name) + 2
    return out


# Title: the names as the model's opening context
def hint_prompt(names):
    """None without names. The most useful names go last: an over-long context
    is cut from the front."""
    return f"{HINT_LEAD} {', '.join(reversed(names))}." if names else None
