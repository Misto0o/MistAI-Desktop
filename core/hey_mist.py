# ============================================================
# HEY MIST MODULE
# ============================================================
#
# The "Hey Mist" wake word (Settings > Speech, Beta, off by default) and the
# short sounds. Everything here runs on this PC: nothing is saved, sent or
# logged but numbers. core/api.py HEY MIST decides when it may listen and what
# a wake does (one listen, like Alt+M).
#
# SECTION INDEX
#   1. MODEL FILES
#   2. 16 KHZ RESAMPLER
#   3. DETECTOR
#   4. STREAM TAP
#   5. WAKE WORD LEFT IN THE WORDS
#   6. SHORT SOUNDS
# ============================================================

import io
import math
import os
import re
import sys
import threading
import time
import wave
from collections import deque

SAMPLE_RATE = 16000
STEP = 1280                    # 80 ms: what the models take at a time
THRESHOLD = 0.5
VAD_THRESHOLD = 0.5
# Kept from before the wake for the command after it. Measured 2026-12-30:
# none loses a first "What", over 0.1 s brings the end of "Mist" back as a word.
LOOKBACK_S = 0.05
RESYNC_GAP_S = 0.5             # the mic was closed this long: start from nothing


# ============================================================
# MODEL FILES
# ============================================================
# hey_mist.onnx is MistAI's own model. The other three are openWakeWord's
# (sound to features, and a voice detector); its ready-made wake words
# ("hey jarvis"...) are never shipped. See MistAI_WakeModel/NOTICE.txt.

MODEL_FOLDER = "MistAI_WakeModel"
MODEL_FILES = ("melspectrogram.onnx", "embedding_model.onnx", "silero_vad.onnx", "hey_mist.onnx")
UNAVAILABLE_MESSAGE = '"Hey Mist" can\'t start: its model did not load.'


# Title: where the model files are
def model_dir():
    """The bundled folder (the exe's unpack folder, else the repository);
    None when a file is missing."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    folder = os.path.join(base, MODEL_FOLDER)
    if all(os.path.isfile(os.path.join(folder, name)) for name in MODEL_FILES):
        return folder
    return None


# ============================================================
# 16 KHZ RESAMPLER
# ============================================================

class To16k:
    """The microphone's 16-bit sound as 16 kHz samples, chunk by chunk.
    A low-pass first: without it the hiss of an "s" folds down into the voice."""

    TAPS = 63

    # Title: one stream at ``rate``
    def __init__(self, rate):
        import numpy as np

        self.rate = rate
        self._step = rate / float(SAMPLE_RATE)
        cut = min(0.5, 0.46 * SAMPLE_RATE / rate)
        n = np.arange(self.TAPS) - (self.TAPS - 1) / 2.0
        taps = np.sinc(2 * cut * n) * np.hamming(self.TAPS)
        self._taps = taps / taps.sum()
        self._past = np.zeros(self.TAPS - 1)
        self._last = 0.0               # the filtered sample before this chunk
        self._at = 1.0                 # the next output, counted from _last

    # Title: one chunk of int16 samples
    def feed(self, samples):
        import numpy as np

        if self.rate == SAMPLE_RATE or not len(samples):
            return samples
        whole = np.concatenate((self._past, samples.astype(np.float64)))
        self._past = whole[-(self.TAPS - 1):]
        clean = np.concatenate(([self._last], np.convolve(whole, self._taps, "valid")))
        self._last = clean[-1]
        end = len(clean) - 1
        count = max(0, int(math.floor((end - self._at) / self._step)) + 1)
        at = self._at + self._step * np.arange(count)
        self._at += self._step * count - end
        out = np.interp(at, np.arange(len(clean)), clean)
        return np.clip(np.rint(out), -32768, 32767).astype(np.int16)


# ============================================================
# DETECTOR
# ============================================================
# openWakeWord's streaming steps (openwakeword 0.6.0 Model.predict with a
# vad_threshold), without the package: it needs scipy and scikit-learn. Every
# 80 ms: sound -> mel frames -> one embedding -> the score of the last 16, which
# counts only when the voice detector heard a voice about half a second ago.

class Detector:
    """feed() the microphone's chunks; True once "Hey Mist" was said."""

    # Title: load the models (raises when a file is missing or broken)
    def __init__(self, folder=None, threshold=THRESHOLD):
        import numpy as np
        import onnxruntime as ort

        folder = folder or model_dir()
        if not folder:
            raise FileNotFoundError("wake word model files")
        options = ort.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1

        def load(name):
            return ort.InferenceSession(os.path.join(folder, name), sess_options=options,
                                        providers=["CPUExecutionProvider"])

        self._mel, self._embed, self._vad, self._wake = (load(name) for name in MODEL_FILES)
        self._wake_input = self._wake.get_inputs()[0].name
        self.threshold = threshold
        self.fired_score = 0.0                       # the score of the last wake
        # What "before any sound" looks like: 4 s of faint noise, as openWakeWord.
        noise = np.random.RandomState(0).randint(-1000, 1000, SAMPLE_RATE * 4).astype(np.int16)
        spec = self._mels(noise)
        windows = np.stack([spec[i:i + 76] for i in range(0, len(spec) - 75, 8)])
        self._start = self._embed.run(None, {"input_1": windows[..., None]})[0].reshape(-1, 96)[-16:]
        self._to16k = None
        self._fed_at = None
        self.reset()

    # Title: forget all sound so far
    def reset(self):
        import numpy as np

        self._rest = np.zeros(0, np.int16)
        self._tail = np.zeros(0, np.int16)           # 480 samples the next mel frames need
        self._spec = np.ones((76, 32), np.float32)
        self._features = self._start
        self._h = self._c = np.zeros((2, 1, 64), np.float32)
        self._voice = deque(maxlen=7)
        self._steps = 0
        self.score = 0.0
        if self._to16k is not None:
            self._to16k = To16k(self._to16k.rate)

    # Title: the mel frames of some sound
    def _mels(self, samples):
        import numpy as np

        out = self._mel.run(None, {"input": samples.astype(np.float32)[None]})[0]
        return out.reshape(-1, 32) / 10 + 2

    # Title: is this 80 ms a voice (0..1)
    def _voiced(self, samples):
        import numpy as np

        scores = []
        for i in range(0, STEP, 640):
            out, self._h, self._c = self._vad.run(None, {
                "input": (samples[i:i + 640] / 32767).astype(np.float32)[None],
                "h": self._h, "c": self._c, "sr": np.array(SAMPLE_RATE, np.int64)})
            scores.append(float(out[0][0]))
        return sum(scores) / len(scores)

    # Title: the score after 80 ms more sound
    def step(self, samples):
        import numpy as np

        sound = np.concatenate((self._tail, samples))
        self._tail = sound[-480:]
        self._spec = np.concatenate((self._spec, self._mels(sound)))[-76:]
        feature = self._embed.run(None, {"input_1": self._spec[None, :, :, None]})[0]
        self._features = np.concatenate((self._features, feature.reshape(1, 96)))[-16:]
        raw = self._wake.run(None, {self._wake_input: self._features[None]})[0]
        self._voice.append(self._voiced(samples))
        self._steps += 1
        heard = list(self._voice)[-7:-4]
        spoken = bool(heard) and max(heard) >= VAD_THRESHOLD
        self.score = float(raw.reshape(-1)[0]) if spoken and self._steps > 5 else 0.0
        return self.score

    # Title: one microphone chunk
    def feed(self, chunk, width, rate, now=None):
        """``now``: when the chunk ended (time.monotonic()); after a gap the
        sound from before it is forgotten."""
        import audioop

        import numpy as np

        if now is not None:
            if self._fed_at is not None and now - self._fed_at > RESYNC_GAP_S:
                self.reset()
            self._fed_at = now
        if width != 2:
            chunk = audioop.lin2lin(chunk, width, 2)
        if self._to16k is None or self._to16k.rate != rate:
            self._to16k = To16k(rate)
        sound = self._to16k.feed(np.frombuffer(chunk, dtype="<i2"))
        self._rest = np.concatenate((self._rest, sound))
        while len(self._rest) >= STEP:
            samples, self._rest = self._rest[:STEP], self._rest[STEP:]
            score = self.step(samples)
            if score >= self.threshold:
                self.fired_score = score
                self.reset()                          # never twice for one "Hey Mist"
                return True
        return False


# ============================================================
# STREAM TAP
# ============================================================

class Tap:
    """A pass-through wrapper on the listening loop's OWN microphone stream
    (like greeting.ClapTap): read() returns each chunk unchanged after the
    detector saw it, and ends the stream (b"") once "Hey Mist" was heard."""

    # Title: listen in on ``stream``
    def __init__(self, stream, detector, width, rate, chunk=1024, clock=time.monotonic):
        self._stream, self._det = stream, detector
        self._width, self._rate, self._clock = width, rate, clock
        self._recent = deque(maxlen=max(1, math.ceil(LOOKBACK_S * rate / chunk)))
        self.fired = self.ended = False

    # Title: the next chunk
    def read(self, size):
        if self.fired:
            return b""
        buf = self._stream.read(size)
        if buf:
            self._recent.append(buf)
            self.fired = self._det.feed(buf, self._width, self._rate, now=self._clock())
        else:
            self.ended = True
        return buf

    # Title: the sound right before the wake (a command said in the same breath)
    def last_chunks(self):
        return list(self._recent)

    # Title: close the real stream
    def close(self):
        return self._stream.close()


# ============================================================
# WAKE WORD LEFT IN THE WORDS
# ============================================================

_LEFTOVER_RX = re.compile(
    r"^\W*(?:(?:hey|hay|hi)\W+)?(?:mist|missed|midst|myst)\b\W*", re.IGNORECASE)


# Title: a command without the end of "Hey Mist" at its start
def without_wake_word(text):
    return _LEFTOVER_RX.sub("", str(text or ""), count=1).strip()


# ============================================================
# SHORT SOUNDS
# ============================================================
# Two soft notes made here, played by Windows (PlaySound), so they never touch
# the voice's own audio stream. A sound never delays the microphone. Not
# winsound: it plays a sound in memory only to its end, and Esc twice cuts it.

SOUND_RATE = 22050
SOUNDS = {"wake": ((660, 0.07), (990, 0.09)), "clap": ((880, 0.07), (880, 0.09))}


# Title: a sound as a WAV file in memory
def sound_wav(name):
    from array import array

    samples = array("h")
    for hz, seconds in SOUNDS[name]:
        n = int(SOUND_RATE * seconds)
        for i in range(n):
            fade = min(1.0, i / 110.0, (n - i) / 440.0)
            samples.append(int(5000 * fade * math.sin(2 * math.pi * hz * i / SOUND_RATE)))
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(SOUND_RATE)
        f.writeframes(samples.tobytes())
    return out.getvalue()


SND_ASYNC, SND_NODEFAULT, SND_MEMORY = 0x1, 0x2, 0x4
_sound_lock = threading.Lock()
_sound_cuts = 0                # stop_sound calls: a sound asked for before one never starts
_wavs = {}                     # kept: Windows reads the memory while it plays


# Title: Windows' PlaySound; no data = stop what it plays
def _play_wav(data, flags=0):
    import ctypes

    play = ctypes.WinDLL("winmm").PlaySoundW
    play.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_uint32]
    play.restype = ctypes.c_int
    return bool(play(data, None, flags))


# Title: play a sound in the background (never raises)
def play_sound(name):
    cuts = _sound_cuts

    def play():
        try:
            with _sound_lock:
                if cuts == _sound_cuts:
                    data = _wavs.setdefault(name, sound_wav(name))
                    _play_wav(data, SND_MEMORY | SND_ASYNC | SND_NODEFAULT)
        except Exception as e:
            print(f"[Sound] not played ({type(e).__name__})")

    threading.Thread(target=play, daemon=True, name="ShortSound").start()


# Title: cut the sound that plays or is about to (never raises)
def stop_sound():
    global _sound_cuts
    try:
        with _sound_lock:
            _sound_cuts += 1
            _play_wav(None)
    except Exception as e:
        print(f"[Sound] not stopped ({type(e).__name__})")
