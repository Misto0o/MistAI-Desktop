# ============================================================
# VOICE MODULE
# ============================================================
#
# Voice helpers: neural text-to-speech with the pyttsx3 fallback, the
# [VoiceTiming] log of one spoken turn, and wake-loop noise recalibration.
#
# SECTION INDEX
#   1. OPTIONAL SPEECH LIBRARIES
#   2. SPEECH LEVEL ENVELOPE
#   3. NEURAL SPEECH
#   4. VOICE CATALOG
#   5. DROPPED UTTERANCE COUNT
#   6. SPEECH MODULE CACHE REPAIR
#   7. VOICE TIMING
#   8. VOICE TURN TIMER
#   9. WAKE CALIBRATION
#   10. NOISE RECALIBRATION POLICY
#   11. SPOKEN ANSWER BUDGET
#   12. NARRATION BUDGET
#   13. SPEECH SANITIZER
# ============================================================

"""
core/tts.py — Neural (edge-tts) text-to-speech with pyttsx3 fallback.

Threading contract (this is what api.py / agent.py rely on):
  - `speaking` is True from the moment say() ACCEPTS text until the last
    queued utterance has finished playing. It is set synchronously inside
    say(), on the caller's thread, so `speak(x); while tts.speaking: ...`
    (or wait_until_done()) can never observe a false "idle" between the
    enqueue and the worker picking it up.
  - interrupt() clears everything queued AND aborts the utterance that is
    currently playing. stop_current_task() calls this.
  - If edge-tts fails (typically: no network), it is retried once with a
    short timeout, then the utterance falls back to pyttsx3, which is
    initialised lazily on the worker thread the first time it's needed
    (comtypes' generated modules go to a user-writable cache, see
    config.configure_comtypes_cache). A fallback that cannot initialise is
    reported once, loudly, instead of leaving MistAI silently mute; every
    utterance dropped for that counts in `dropped`, so callers that wait for
    an answer know their question was never heard.
"""

import asyncio
import inspect
import io
import threading
import time
from queue import Queue, Empty

from .config import (
    EDGE_TTS_VOICE,
    FALLBACK_VOICES,
    VOICE_PITCH_DEFAULT,
    VOICE_PITCH_MAX,
    VOICE_PITCH_MIN,
    VOICE_RATE_DEFAULT,
    VOICE_RATE_MAX,
    VOICE_RATE_MIN,
    clamp_int,
    voice_name_ok,
    configure_comtypes_cache,
    WAKE_ENERGY_MAX,
    WAKE_ENERGY_MIN,
    WAKE_RECAL_AFTER_FAILURES,
    WAKE_RECAL_IDLE_S,
    WAKE_RECAL_RETRY_S,
    WAKE_FLOOR_SHARE,
    WAKE_RECOVER_STEP,
)


# ============================================================
# OPTIONAL SPEECH LIBRARIES
# ============================================================

try:
    import edge_tts
    import sounddevice as sd
    import soundfile as sf

    EDGE_TTS_AVAILABLE = True
except ImportError:
    EDGE_TTS_AVAILABLE = False
    sd = None


# ============================================================
# SPEECH LEVEL ENVELOPE
# ============================================================

ENVELOPE_HZ = 50      # level values per second of decoded speech


def rms_envelope(data, samplerate, hz=ENVELOPE_HZ):
    """The RMS of each 1/hz-second window of decoded audio (float samples,
    mono or (frames, channels)), divided by the loudest window: a tuple of
    0..1 values, one per window. Empty audio or a bad rate gives ()."""
    try:
        import numpy as np

        a = np.asarray(data, dtype="float32")
        if a.ndim > 1:
            a = np.sqrt(np.mean(np.square(a), axis=1))   # channels -> one RMS per frame
        else:
            a = np.abs(a)
        rate, hz = float(samplerate), float(hz)
        if not (rate > 0 and hz > 0):
            return ()
        step = max(1, int(round(rate / hz)))
    except Exception:
        return ()
    if a.size == 0:
        return ()
    n = -(-a.size // step)                                # windows, the last one partial
    padded = np.zeros(n * step, dtype="float32")
    padded[:a.size] = a
    windows = padded.reshape(n, step)
    counts = np.full(n, step, dtype="float32")
    counts[-1] = a.size - (n - 1) * step
    rms = np.sqrt(np.sum(np.square(windows), axis=1) / counts)
    top = float(rms.max())
    if not top > 0:
        return tuple(0.0 for _ in range(n))
    return tuple(float(v) for v in np.clip(rms / top, 0.0, 1.0))


# ============================================================
# NEURAL SPEECH
# ============================================================
#
# PLAYBACK STREAM LIFECYCLE. Each edge-tts line plays through its OWN
# sounddevice OutputStream (_Playback), never sounddevice's process-global
# play()/wait()/stop(): those closed one PortAudio stream from two threads
# at once (a cut's stop() + the TTS thread's wait(); Pa_CloseStream drops
# the GIL), a heap corruption (0xC0000374) during a spoken confirmation.
# Rules: only the TTS worker thread opens, aborts and closes a stream, under
# NeuralTTS._stream_lock, exactly once; another thread (cut_narration,
# interrupt) only marks the playback cut and sets its wake event; a cut with
# nothing playing does nothing; a new stream waits up to STREAM_IDLE_WAIT_S
# for the previous one to be closed. MISTAI_BISECT_NO_CUT_STOP=1 (diagnostic,
# read at call time): cut_narration still drops queued narration but lets a
# playing line finish.

STREAM_IDLE_WAIT_S = 1.0

# WHAT BECAME OF A LINE. say() only queues: whether anything was heard is known
# when the line ends. say() and say_narration() return a SpeechReport that ends
# exactly once: "played" (all its audio went out, in about its own length),
# "cut" (interrupted, also while still queued), "silent" (the audio held no
# sound) or "failed" (no voice, or the sound device took it too fast or gave
# up). "spoken" is logged only for "played". It cannot tell a muted PC.
SILENT_PEAK = 0.001            # full scale = 1.0
MIN_PLAY_SHARE = 0.5           # played in less of its length than this = not played
MIN_FALLBACK_S_PER_WORD = 0.05  # pyttsx3 returning sooner said nothing


# One queued line's outcome, for whoever asked for it
class SpeechReport:
    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = []
        self.outcome, self.seconds, self.total = "", 0.0, 0.0

    @property
    def played(self):
        return self.outcome == "played"

    def on_end(self, fn):
        """Call ``fn(report)`` when the line has ended (now, if it has)."""
        with self._lock:
            if not self.outcome:
                self._waiting.append(fn)
                return
        self._call(fn)

    # The engine: the line ended. Only the first call counts; holds no lock in fn
    def end(self, outcome, seconds=0.0, total=0.0):
        with self._lock:
            if self.outcome:
                return
            self.seconds, self.total, self.outcome = seconds, total, outcome
            waiting, self._waiting = self._waiting, []
        for fn in waiting:
            self._call(fn)

    def _call(self, fn):
        try:
            fn(self)
        except Exception as e:
            print(f"[TTS] speech report failed ({type(e).__name__})")

    # For the log: "8.4s", "cut after 1.2s of 8.4s", "silent", "failed"
    def describe(self):
        if self.played:
            return f"{self.seconds:.1f}s"
        if self.outcome == "cut":
            return (f"cut after {self.seconds:.1f}s" + (f" of {self.total:.1f}s" if self.total else "")
                    if self.seconds else "cut before it started")
        return self.outcome or "not finished"


# A queue entry: a plain (generation, text[, narration number]) tuple + its report
class _Line(tuple):
    report = None

    @classmethod
    def make(cls, fields, report):
        line = cls(fields)
        line.report = report
        return line


# Queue entries that will never be spoken; never call it holding a lock
def _end_dropped(items):
    for it in items:
        report = getattr(it, "report", None)
        if report is not None:
            report.end("cut")


# MISTAI_BISECT_NO_CUT_STOP: narration is never stopped mid-play (bisect only)
def bisect_no_cut_stop():
    import os

    return os.environ.get("MISTAI_BISECT_NO_CUT_STOP", "").strip().lower() in (
        "1", "true", "yes", "on")


# One line's owned output stream: opened, aborted and closed by one thread
class _Playback:
    """The decoded samples of one line on their own OutputStream (the same
    stream sounddevice's play() would open: samplerate, channels from the data, its
    dtype, no priming). ``wake`` is set when the audio has finished or the
    playback was cut; the owner then calls close() once."""

    def __init__(self, data, samplerate):
        import numpy as np

        self.data, self.samplerate = data, samplerate
        a = np.asarray(data)
        if a.dtype == np.float64:
            a = a.astype("float32")          # what sounddevice's play() does too
        self._frames = a if a.ndim >= 2 else a.reshape(-1, 1)   # mono = one column
        self.pos = 0
        self.wake = threading.Event()
        self.cut = False
        self.closed = False
        self.stream = None

    # The PortAudio callback: copy the next block, then end (sd.play's own rule)
    def callback(self, outdata, frames, time_info, status):
        n = max(0, min(len(self._frames) - self.pos, len(outdata)))
        if n:
            outdata[:n] = self._frames[self.pos:self.pos + n]
        outdata[n:] = 0
        if not n:
            raise sd.CallbackAbort
        self.pos += n

    # What became of the line, ``elapsed`` seconds after it started (owner thread)
    def outcome(self, elapsed):
        total = len(self._frames) / float(self.samplerate)
        sent = self.pos / float(self.samplerate)
        if self.cut:
            return "cut", min(sent, elapsed), total
        if sent < total or elapsed < total * MIN_PLAY_SHARE:
            return "failed", min(sent, elapsed), total
        top = abs(self._frames).max() if len(self._frames) else 0
        if self._frames.dtype.kind == "i":
            top = top / 32768.0
        return ("played" if top > SILENT_PEAK else "silent"), total, total

    # Runs on PortAudio's thread when the stream ends: only wakes the owner
    def finished(self):
        self.wake.set()

    # Open and start the stream (owner thread)
    def open(self):
        self.stream = sd.OutputStream(
            samplerate=self.samplerate, channels=self._frames.shape[1],
            dtype=self._frames.dtype, callback=self.callback,
            finished_callback=self.finished,
            prime_output_buffers_using_stream_callback=False)
        self.stream.start()


def network_blocked_kind(exc):
    """"certificate" or "connection" when an edge-tts failure means the
    network refuses the voice service (TLS interception, a blocked host, no
    route), else "" (timeouts and the rest may be transient). Walks the
    exception's cause/context chain; matches by type, never by message.
    Never suggests or applies a certificate workaround."""
    import socket
    import ssl

    seen, kind = set(), ""
    e = exc
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        names = [c.__name__ for c in type(e).__mro__]
        if isinstance(e, ssl.SSLError) or any("Certificate" in n or n == "ClientSSLError"
                                              for n in names):
            return "certificate"
        if isinstance(e, (ConnectionRefusedError, socket.gaierror)) or \
                "ClientConnectorError" in names:
            kind = "connection"
        e = e.__cause__ or e.__context__
    return kind


# True when edge-tts refused the voice itself (bad name, no audio for it)
def _voice_refused(exc):
    """A ValueError (edge-tts validates the voice name) or NoAudioReceived
    (the service knows no such voice). Network errors are not refusals."""
    names = {c.__name__ for c in type(exc).__mro__}
    return "ValueError" in names or "NoAudioReceived" in names


class NeuralTTS:
    # After an edge-tts failure (no network, TLS interception, ...) skip the
    # network for this long and go straight to pyttsx3, instead of paying a
    # failed round-trip on every utterance.
    NEURAL_COOLDOWN = 600.0
    # edge-tts timeouts (seconds): the first try, then one short retry before
    # the fallback (a one-off connection timeout should not cost the voice).
    NEURAL_CONNECT_S, NEURAL_TIMEOUT_S = 6, 20
    RETRY_CONNECT_S, RETRY_TIMEOUT_S = 3, 8
    NO_ENGINE_MESSAGE = (
        "Voice output is not working: neither the online voice nor the Windows "
        "voice could start. MistAI will show its replies and questions on "
        "screen instead.")
    # A certificate or connection failure (network_blocked_kind) is not
    # transient: no retry, no online voice for this long, and the user is
    # told once per session. A later probe is one try, silent.
    BLOCKED_COOLDOWN = 1800.0
    BLOCKED_MESSAGE = ("The voice service looks blocked on this network; "
                       "using the built-in voice.")

    def __init__(self, on_error=None):
        self._q = Queue()
        self._neural_down_until = 0.0
        self._blocked_warned = False
        self._gender = "none"
        # The chosen voice ("" = the Gender mapping), rate % and pitch Hz
        # (set_voice); a chosen voice edge-tts refused is noted here.
        self._voice_name, self._rate, self._pitch = "", 0, 0
        self._voice_rejected = ""
        self._on_error = on_error

        # -- speaking-state bookkeeping --------------------------------------
        # _outstanding counts utterances that have been accepted by say() and
        # not yet finished (queued + the one playing). Guarded by _cv so that
        # wait_until_done() can block on it instead of polling.
        self._cv = threading.Condition()
        self._outstanding = 0
        # Monotonic time the last utterance finished and nothing was left
        # (diagnostics: MISTAI_VOICE_DIAG's since_tts). None until then.
        self.finished_at = None
        # Bumped by interrupt(); an utterance whose generation is older than
        # the current one is dropped (even if its synthesis already finished).
        self._generation = 0
        # Narration (say_narration) is the one kind of speech that a more
        # important line cuts (cut_narration): its queue items carry a third
        # field, their enqueue number; every narration item numbered up to
        # _narration_cut_seq is skipped, and _current_narration says the
        # utterance now being spoken is one. All three under _cv.
        self._seq = 0
        self._narration_cut_seq = 0
        self._current_narration = False
        # sounddevice.stop() is process-global. This flag is deliberately
        # narrower than `speaking`: it is set only while *our* sounddevice
        # playback is active, never while text is queued or being synthesized.
        self._sounddevice_playing = threading.Event()
        # The playing line's owned stream (_Playback) and its lock; see
        # PLAYBACK STREAM LIFECYCLE. _stream_idle is set while no stream is open.
        self._stream_lock = threading.Lock()
        self._playback = None
        self._stream_idle = threading.Event()
        self._stream_idle.set()
        # The speech level (level()): (envelope, monotonic start of sd.play)
        # while edge-tts audio plays, else None; one tuple, swapped whole.
        self._play = None
        # True while the pyttsx3 fallback speaks: it plays through SAPI, so
        # there are no samples and no level.
        self._fallback_speaking = False

        # -- fallback engine (lazy) ------------------------------------------
        self._engine = None
        self._engine_failed = False
        self._fallback_warned = False
        # Utterances dropped because no engine could speak them (read by the
        # question/confirmation waits: an unheard question waits longer).
        self.dropped = 0

        threading.Thread(target=self._worker, daemon=True, name="TTS").start()
        if EDGE_TTS_AVAILABLE:
            print("[TTS] edge-tts ready (pyttsx3 fallback on demand)")
        else:
            print("[TTS] edge-tts unavailable -- using pyttsx3")

    # -- Public state ---------------------------------------------------------

    @property
    def speaking(self):
        with self._cv:
            return self._outstanding > 0

    def level(self, now=None):
        """The playing speech's loudness 0..1 at this moment (its RMS
        envelope at the time since sd.play started); 0.0 when nothing plays;
        None while the pyttsx3 fallback speaks (no samples to measure)."""
        if getattr(self, "_fallback_speaking", False):
            return None
        play = getattr(self, "_play", None)
        if play is None:
            return 0.0
        envelope, started = play
        t = (time.monotonic() if now is None else now) - started
        i = int(t * ENVELOPE_HZ)
        if i < 0 or i >= len(envelope):
            return 0.0
        return envelope[i]

    @property
    def no_engine(self):
        """True when nothing can speak right now: the offline voice failed to
        start and the online voice is unavailable or cooling down."""
        return bool(getattr(self, "_engine_failed", False)) and (
            not EDGE_TTS_AVAILABLE
            or time.monotonic() < getattr(self, "_neural_down_until", 0.0))

    def wait_until_done(self, timeout=None):
        """Block until nothing is queued or playing. Returns False on timeout."""
        with self._cv:
            return self._cv.wait_for(lambda: self._outstanding == 0, timeout=timeout)

    def set_gender(self, g):
        self._gender = g
        if EDGE_TTS_AVAILABLE:
            print(f"[TTS] Gender set to {g} -> {EDGE_TTS_VOICE.get(g, 'default')}")

    # Set the chosen edge-tts voice, rate (%) and pitch (Hz); read at each line
    def set_voice(self, name="", rate=0, pitch=0):
        """``name`` "" = the Gender mapping. Rate and pitch are clamped
        (config VOICE_*); a voice the service rejected before is tried again
        after a new set_voice. Takes effect on the next line synthesized."""
        name = str(name or "").strip()
        self._voice_name = name if voice_name_ok(name) else ""
        self._rate = clamp_int(rate, VOICE_RATE_MIN, VOICE_RATE_MAX, VOICE_RATE_DEFAULT)
        self._pitch = clamp_int(pitch, VOICE_PITCH_MIN, VOICE_PITCH_MAX, VOICE_PITCH_DEFAULT)
        self._voice_rejected = ""

    # The Gender-mapped voice (the default when no voice is chosen)
    def _gender_voice(self):
        return EDGE_TTS_VOICE.get(getattr(self, "_gender", "none"), EDGE_TTS_VOICE["none"])

    def _voice(self):
        name = getattr(self, "_voice_name", "")
        if name and name != getattr(self, "_voice_rejected", ""):
            return name
        return self._gender_voice()

    # edge-tts's own rate and pitch strings ("-8%", "+0Hz"), clamped
    def _prosody(self):
        rate = clamp_int(getattr(self, "_rate", 0), VOICE_RATE_MIN, VOICE_RATE_MAX,
                         VOICE_RATE_DEFAULT)
        pitch = clamp_int(getattr(self, "_pitch", 0), VOICE_PITCH_MIN, VOICE_PITCH_MAX,
                          VOICE_PITCH_DEFAULT)
        return f"{rate:+d}%", f"{pitch:+d}Hz"

    # -- Public control -------------------------------------------------------

    def say(self, text, interrupt=False):
        """Queue `text`. With interrupt=True, everything queued is dropped and
        the current utterance is cut off first. Note the ordering: interrupt
        is honoured even when `text` is empty, so say("", interrupt=True)
        is a valid "shut up" call (it used to be a silent no-op). The text
        is cleaned for the voice first (clean_for_speech), for edge-tts and
        the pyttsx3 fallback alike. Returns the line's SpeechReport (None
        when nothing was queued)."""
        if interrupt:
            self.interrupt()
        text = clean_for_speech(text)
        if not text:
            return None
        report = SpeechReport()
        # Queued under the lock: a cut between the stamp and the queue would
        # leave this line with an old generation, dropped without a word.
        with self._cv:
            self._outstanding += 1
            self._q.put(_Line.make((self._generation, text), report))
        return report

    def say_narration(self, text):
        """Queue ``text`` as narration: spoken like say(), but dropped (or
        cut off mid-word) by the next cut_narration(). Cleaned for the voice
        first, and reported, like say()."""
        text = clean_for_speech(text)
        if not text:
            return None
        report = SpeechReport()
        with self._cv:
            self._seq += 1
            self._outstanding += 1
            self._q.put(_Line.make((self._generation, text, self._seq), report))
        return report

    def cut_narration(self):
        """Drop queued narration and cut off narration now playing; other
        queued speech keeps its place. Returns how many lines were cut."""
        with self._cv:
            self._narration_cut_seq = self._seq
            current = self._current_narration
            with self._q.mutex:
                items = list(self._q.queue)
                keep = [it for it in items if len(it) < 3]
                gone = [it for it in items if len(it) >= 3]
                dropped = len(gone)
                if current:
                    # The playing one is stopped by its generation: re-stamp
                    # what stays queued so only that utterance goes stale.
                    self._generation += 1
                    keep = [_Line.make((self._generation,) + tuple(it[1:]),
                                       getattr(it, "report", None)) for it in keep]
                self._q.queue.clear()
                self._q.queue.extend(keep)
            if current and bisect_no_cut_stop():
                current = False               # bisect: the playing line plays out
            self._outstanding = max(0, self._outstanding - dropped)
            if current:
                # Only a signal: the TTS thread aborts and closes the stream.
                self._signal_cut()
            self._cv.notify_all()
        _end_dropped(gone)
        if current:
            try:
                if self._engine is not None and getattr(self, "_fallback_speaking", False):
                    self._engine.stop()
            except Exception:
                pass
        return dropped + int(current)

    def interrupt(self):
        """Drop queued speech and abort the utterance currently playing."""
        with self._cv:
            self._generation += 1
            # Drain the queue under the queue's own mutex, then correct the
            # outstanding count by however many we discarded.
            with self._q.mutex:
                gone = list(self._q.queue)
                self._q.queue.clear()
            self._outstanding = max(0, self._outstanding - len(gone))
            # Cut our own playing line only (never sounddevice's global
            # stop()): a signal; the TTS thread aborts and closes the stream.
            self._signal_cut()
            self._cv.notify_all()
        _end_dropped(gone)
        try:
            if self._engine is not None:
                self._engine.stop()
        except Exception:
            pass

    # -- Playback stream (see PLAYBACK STREAM LIFECYCLE) ------------------------

    # The stream lock and idle event (made on first use for test shells)
    def _stream_state(self):
        d = self.__dict__
        lock = d.setdefault("_stream_lock", threading.Lock())
        idle = d.get("_stream_idle")
        if idle is None:
            fresh = threading.Event()
            fresh.set()
            idle = d.setdefault("_stream_idle", fresh)
        return lock, idle

    # Mark the playing line cut and wake its owner; never a PortAudio call
    def _signal_cut(self):
        """Any thread. True when a playing line was told to stop; a line
        already cut, closed or nothing playing = False (a no-op)."""
        lock, _idle = self._stream_state()
        with lock:
            pb = getattr(self, "_playback", None)
            if pb is None or pb.closed or pb.cut:
                return False
            pb.cut = True
            pb.wake.set()
            return True

    # Wait (short timeout) until the previous line's stream has been closed
    def _wait_stream_idle(self, timeout=None):
        _lock, idle = self._stream_state()
        wait_s = STREAM_IDLE_WAIT_S if timeout is None else timeout
        if idle.wait(wait_s):
            return True
        print(f"[TTS] previous playback still closing after {wait_s:.1f}s")
        return False

    # Open and start a stream for one line (TTS thread; call _wait_stream_idle first)
    def _open_playback(self, data, samplerate):
        lock, idle = self._stream_state()
        pb = _Playback(data, samplerate)
        with lock:
            idle.clear()
            self._playback = pb
            try:
                pb.open()
            except BaseException:
                self._close_locked(pb, idle)
                raise
        return pb

    # Close one line's stream exactly once (TTS thread)
    def _finish_playback(self, pb):
        lock, idle = self._stream_state()
        with lock:
            self._close_locked(pb, idle)

    # Abort (when cut) and close under the stream lock; the reference cleared
    def _close_locked(self, pb, idle):
        if pb.closed:
            return
        pb.closed = True
        stream, pb.stream = pb.stream, None
        if getattr(self, "_playback", None) is pb:
            self._playback = None
        try:
            if stream is not None:
                if pb.cut:
                    stream.abort(ignore_errors=True)
                stream.close(ignore_errors=True)
        except Exception as e:
            print(f"[TTS] stream close failed ({type(e).__name__})")
        finally:
            idle.set()

    # -- Worker ---------------------------------------------------------------

    def _worker(self):
        while True:
            item = self._q.get()
            gen, text = item[0], item[1]
            # Whatever plays the line says how it ended; a line nothing
            # played was out of date (interrupted).
            self._ended = ("cut", 0.0, 0.0)
            try:
                with self._cv:
                    narration = len(item) > 2
                    if narration and item[2] <= getattr(self, "_narration_cut_seq", 0):
                        continue                      # cut while it was queued
                    self._current_narration = narration
                self._speak_one(gen, text)
            except Exception as e:
                self._ended = ("failed", 0.0, 0.0)
                self.dropped = getattr(self, "dropped", 0) + 1
                print(f"[TTS] Utterance dropped ({type(e).__name__})")
            finally:
                with self._cv:
                    self._current_narration = False
                    self._outstanding = max(0, self._outstanding - 1)
                    if self._outstanding == 0:
                        self.finished_at = time.monotonic()
                    self._cv.notify_all()
                report = getattr(item, "report", None)
                if report is not None:
                    report.end(*self._ended)
                self._q.task_done()

    def _speak_one(self, gen, text):
        # Interrupted while sitting in the queue? Skip it.
        with self._cv:
            if gen != self._generation:
                return
        if EDGE_TTS_AVAILABLE and time.monotonic() >= self._neural_down_until:
            try:
                self._neural(text, gen)
                return
            except Exception as e:
                first, blocked = type(e).__name__, network_blocked_kind(e)
            with self._cv:
                if gen != self._generation:
                    return
            if blocked:
                self._neural_blocked(first, blocked)
            else:
                # One short retry: a single connection timeout is often transient.
                print(f"[TTS] edge-tts failed ({first}) -- retrying once")
                try:
                    self._neural(text, gen, retry=True)
                    return
                except Exception as e:
                    with self._cv:
                        if gen != self._generation:
                            return
                    blocked = network_blocked_kind(e)
                    if blocked:
                        self._neural_blocked(type(e).__name__, blocked)
                    else:
                        self._neural_down_until = time.monotonic() + self.NEURAL_COOLDOWN
                        print(
                            f"[TTS] edge-tts failed again ({type(e).__name__}) -- using "
                            f"pyttsx3 for the next {self.NEURAL_COOLDOWN / 60:.0f} min"
                        )
        self._fallback(text, gen)

    def _neural_blocked(self, name, kind):
        """A certificate/connection failure: the built-in voice for
        BLOCKED_COOLDOWN, and BLOCKED_MESSAGE once per session."""
        self._neural_down_until = time.monotonic() + self.BLOCKED_COOLDOWN
        print(f"[TTS] edge-tts {kind} error ({name}) -- no retry; using pyttsx3 for "
              f"the next {self.BLOCKED_COOLDOWN / 60:.0f} min")
        if not getattr(self, "_blocked_warned", False):
            self._blocked_warned = True
            self._report_error(self.BLOCKED_MESSAGE)

    def _neural(self, text, gen, retry=False):
        connect_s = self.RETRY_CONNECT_S if retry else self.NEURAL_CONNECT_S
        total_s = self.RETRY_TIMEOUT_S if retry else self.NEURAL_TIMEOUT_S
        rate, pitch = self._prosody()
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:

            async def _synth(voice):
                # Only non-default values are passed (edge-tts's own defaults
                # are +0% / +0Hz), so the default call is unchanged.
                extra = {k: v for k, v in (("rate", rate), ("pitch", pitch))
                         if v not in ("+0%", "+0Hz")}
                c = edge_tts.Communicate(text, voice, connect_timeout=connect_s, **extra)
                chunks = []
                async for ch in c.stream():
                    if ch["type"] == "audio":
                        chunks.append(ch["data"])
                return b"".join(chunks)

            voice = self._voice()
            try:
                audio = loop.run_until_complete(asyncio.wait_for(_synth(voice), timeout=total_s))
            except Exception as e:
                # A chosen voice the service or library refuses: the Gender
                # voice from now on (until a new set_voice), said once.
                if voice == self._gender_voice() or not _voice_refused(e):
                    raise
                self._voice_rejected = voice
                print(f"[TTS] chosen voice rejected ({type(e).__name__}) -- using the "
                      "Gender voice")
                audio = loop.run_until_complete(
                    asyncio.wait_for(_synth(self._gender_voice()), timeout=total_s))
        finally:
            loop.close()

        if not audio:
            raise RuntimeError("edge-tts returned no audio")
        data, sr_ = sf.read(io.BytesIO(audio), dtype="float32")
        self._play_audio(data, sr_, gen)

    # Play decoded samples on this (TTS) thread until they end or are cut
    def _play_audio(self, data, sr_, gen):
        # Synthesis is a network round-trip; an interrupt may have landed
        # while we were waiting for it. Don't play stale audio.
        self._wait_stream_idle()          # a cut line's close has finished
        # Keep the generation check and the stream's start under one lock. An
        # interrupt can then either reject this stale utterance before play,
        # or find the playback it just started and mark it cut.
        with self._cv:
            if gen != self._generation:
                return
            pb = self._open_playback(data, sr_)
            started = time.monotonic()
            self._sounddevice_playing.set()
        try:
            # The level envelope is computed after play started (the stream
            # plays on PortAudio's thread), so it never delays the voice.
            self._play = (rms_envelope(data, sr_), started)
            pb.wake.wait()  # the audio ended, or a cut woke it
            self._ended = pb.outcome(time.monotonic() - started)
        finally:
            self._play = None
            self._sounddevice_playing.clear()
            self._finish_playback(pb)   # the single abort/close, on this thread

    def _ensure_engine(self):
        """Lazy pyttsx3 init, on the worker thread (pyttsx3 engines are not
        happy being driven from a thread other than the one that created
        them). comtypes' generated modules are pointed at MistAI's own cache
        first; a failed init is retried once after repairing that cache
        (_repair_speech_cache). Returns False, and says why once, if it
        can't be created."""
        if self._engine is not None:
            return True
        if self._engine_failed:
            return False
        configure_comtypes_cache()
        first = None
        for attempt in (1, 2):
            try:
                import pyttsx3

                self._engine = pyttsx3.init()
                self._engine.setProperty("rate", 168)
                print("[TTS] pyttsx3 fallback initialised"
                      + (" (after a cache repair)" if attempt == 2 else ""))
                return True
            except Exception as e:
                if attempt == 1:
                    first = type(e).__name__
                    print(f"[TTS] pyttsx3 init failed ({first}) -- repairing the "
                          "speech module cache and retrying once")
                    _repair_speech_cache()
                    continue
                self._engine = None
                self._engine_failed = True
                print(f"[TTS] pyttsx3 unavailable ({first}, then {type(e).__name__})")
        if not self._fallback_warned:
            self._fallback_warned = True
            self._report_error(self.NO_ENGINE_MESSAGE)
        return False

    def _report_error(self, message):
        print(f"[TTS] !! {message}")
        if getattr(self, "_on_error", None):
            try:
                self._on_error(message)
            except Exception:
                pass

    def _fallback(self, text, gen):
        with self._cv:
            if gen != self._generation:
                return
        if not self._ensure_engine():
            raise RuntimeError("no fallback engine")
        with self._cv:
            if gen != self._generation:
                return
        self._fallback_speaking = True
        started = time.monotonic()
        try:
            self._engine.say(text)
            self._engine.runAndWait()
        finally:
            self._fallback_speaking = False
        took = time.monotonic() - started
        with self._cv:
            stale = gen != self._generation
        self._ended = ("cut" if stale else "played"
                       if took >= MIN_FALLBACK_S_PER_WORD * len(text.split()) else "failed",
                       took, 0.0)


# ============================================================
# VOICE CATALOG
# ============================================================
# The voices the Settings picker offers: edge-tts's own list, fetched once
# per session (a failed fetch is tried again at most every RETRY_S), else the
# built-in config.FALLBACK_VOICES. Entries: name, gender, locale, tags.

class VoiceCatalog:
    FETCH_TIMEOUT_S = 6
    RETRY_S = 300.0

    def __init__(self, fetch=None):
        self._lock = threading.Lock()
        self._online = None            # the fetched list, once it worked
        self._tried_at = None
        self._fetch = fetch            # tests: a stand-in for edge_tts.list_voices

    # The built-in list, in the same shape as a fetched one
    @staticmethod
    def offline_voices():
        return [{"name": n, "gender": g, "locale": n.rsplit("-", 1)[0], "tags": list(t)}
                for n, g, t in FALLBACK_VOICES]

    # edge-tts's raw voice list (a network call), or raises
    def _list_voices(self):
        if self._fetch is not None:
            return self._fetch()
        if not EDGE_TTS_AVAILABLE:
            raise RuntimeError("edge-tts unavailable")
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                asyncio.wait_for(edge_tts.list_voices(), timeout=self.FETCH_TIMEOUT_S))
        finally:
            loop.close()

    # One fetched entry in the picker's shape; None when it has no usable name
    @staticmethod
    def _entry(v):
        name = str((v or {}).get("ShortName") or "")
        if not voice_name_ok(name):
            return None
        tag = v.get("VoiceTag") or {}
        tags = [str(t) for t in (tag.get("VoicePersonalities") or [])][:4]
        return {"name": name, "gender": str(v.get("Gender") or ""),
                "locale": str(v.get("Locale") or name.rsplit("-", 1)[0]), "tags": tags}

    # Fetch the list once (or again after RETRY_S when it failed); returns the source
    def load(self, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._online is not None:
                return "online"
            if self._tried_at is not None and now - self._tried_at < self.RETRY_S:
                return "offline"
            self._tried_at = now
            try:
                raw = self._list_voices()
                entries = [e for e in (self._entry(v) for v in raw or []) if e]
            except Exception as e:
                print(f"[Voice] voice list not fetched ({type(e).__name__}) -- built-in list")
                return "offline"
            if not entries:
                print("[Voice] voice list empty -- built-in list")
                return "offline"
            self._online = sorted(entries, key=lambda e: (e["locale"], e["name"]))
            print(f"[Voice] voice list fetched: {len(self._online)} voices")
            return "online"

    # The voices to show: (list, "online"|"offline"); English only by default
    def voices(self, english_only=True, fetch=True):
        source = self.load() if fetch else ("online" if self._online else "offline")
        items = list(self._online) if source == "online" else self.offline_voices()
        if english_only:
            items = [v for v in items if v["locale"].lower().startswith("en-")]
        return items, source

    # True / False when the fetched list says; None when only the built-in list is known
    def known(self, name):
        if self._online is not None:
            return any(v["name"] == name for v in self._online)
        if any(n == name for n, _g, _t in FALLBACK_VOICES):
            return True
        return None


# ============================================================
# DROPPED UTTERANCE COUNT
# ============================================================

def dropped_count(engine):
    """An engine's dropped-utterance count (NeuralTTS.dropped); 0 for a
    stand-in without one. Compare it before and after a question: a change
    means the question was never spoken."""
    n = getattr(engine, "dropped", 0)
    return n if isinstance(n, int) else 0


# ============================================================
# SPEECH MODULE CACHE REPAIR
# ============================================================

# pyttsx3's SAPI driver imports comtypes.gen.SpeechLib, which comtypes builds
# from the SAPI type library on first use. A cached copy that is truncated or
# from another comtypes version raises (SyntaxError, AttributeError...), which
# pyttsx3's own "except ImportError" does not catch, so the import fails for
# good. The repair forgets the half-imported modules and rebuilds the SAPI
# wrapper: into MistAI's cache (overwriting a bad copy there), else in memory
# only, which needs no disk at all.

_SPEECH_MODULES = ("pyttsx3.drivers.sapi5", "comtypes.gen.SpeechLib")
_SAPI_WRAPPER_PREFIX = "comtypes.gen._C866CA3A_32F7_11D2_9602_00C04F8EE628"


def _forget_speech_modules():
    import sys

    for name in list(sys.modules):
        if name in _SPEECH_MODULES or name.startswith(_SAPI_WRAPPER_PREFIX):
            sys.modules.pop(name, None)


def _repair_speech_cache(create=None, load=None):
    """Rebuild comtypes' SAPI wrapper; returns "dir", "memory" or "" (it
    failed both ways). Never raises. create / load: the COM factory and the
    module import (tests)."""
    try:
        if create is None:
            import comtypes.client

            create = comtypes.client.CreateObject
    except Exception:
        return ""
    for mode in ("dir", "memory"):
        _forget_speech_modules()
        if mode == "memory":
            configure_comtypes_cache(memory_only=True)
        try:
            create("SAPI.SpVoice")                    # generates the wrapper modules
            import importlib

            importlib.invalidate_caches()
            (load or importlib.import_module)("comtypes.gen.SpeechLib")
            print(f"[TTS] speech module cache rebuilt ({mode})")
            return mode
        except Exception as e:
            print(f"[TTS] speech module rebuild failed ({mode}, {type(e).__name__})")
    return ""


# ============================================================
# VOICE TIMING
# ============================================================

# core/voice_timing.py — [VoiceTiming] log lines for one spoken turn.
#
# A turn starts when the wake clip ends (or when a follow-up listen opens).
# Each mark logs the seconds since the previous mark and since the start, and
# the turn ends at the first agent step, a chat reply, or a failed listen.
# Durations and mark names only, never transcript text.

# ============================================================
# VOICE TURN TIMER
# ============================================================

class VoiceTimer:
    def __init__(self, clock=time.monotonic, log=print):
        self._clock = clock
        self._log = log
        self._lock = threading.Lock()
        self._label = ""
        self._t0 = None
        self._last = None

    @property
    def active(self):
        with self._lock:
            return self._t0 is not None

    @property
    def label(self):
        """The active turn's label, or "" when no turn is active."""
        with self._lock:
            return self._label if self._t0 is not None else ""

    def now(self):
        """The timer's clock (a press is stamped with it before its turn starts)."""
        return self._clock()

    def start(self, label, t0=None):
        with self._lock:
            self._label = label
            self._t0 = self._clock() if t0 is None else t0
            self._last = self._t0

    def mark(self, name, end=False):
        """Log one step of the active turn; a no-op when none is active."""
        with self._lock:
            if self._t0 is None:
                return
            now = self._clock()
            delta, total = now - self._last, now - self._t0
            self._last = now
            label = self._label
            if end:
                self._t0 = None
        self._log(f"[VoiceTiming] {label}: {name} +{delta:.2f}s (total {total:.2f}s)")


# ============================================================
# WAKE CALIBRATION
# ============================================================

# core/wake_calibration.py — when the wake loop re-measures room noise.
#
# The wake loop runs with a fixed energy threshold (dynamic adjustment raised
# the bar during a loud "hey" until a quiet "mist" counted as silence). A fixed
# threshold goes stale, so it is re-calibrated:
#   * at startup,
#   * after WAKE_RECAL_IDLE_S with no clip heard,
#   * after WAKE_RECAL_AFTER_FAILURES untranscribable clips in a row (noise is
#     opening clips: the threshold is too low),
#   * once, WAKE_RECAL_RETRY_S after a result outside the band (it is clamped
#     meanwhile; a second out-of-band result is kept, clamped, to avoid a loop).
# A recalibration forced by untranscribed clips never lowers the threshold
# below WAKE_FLOOR_SHARE of the startup one and lowers it at most
# WAKE_RECOVER_STEP per calibration (raising is free); ``note`` then says why
# (numbers only) for the caller's log line.
# Pure bookkeeping: the caller owns the microphone, TTS and lock checks.

# ============================================================
# NOISE RECALIBRATION POLICY
# ============================================================

class WakeCalibration:
    def __init__(self, low=WAKE_ENERGY_MIN, high=WAKE_ENERGY_MAX,
                 idle_s=WAKE_RECAL_IDLE_S, max_failures=WAKE_RECAL_AFTER_FAILURES,
                 retry_s=WAKE_RECAL_RETRY_S, floor_share=WAKE_FLOOR_SHARE,
                 recover_step=WAKE_RECOVER_STEP):
        self.low, self.high = low, high
        self.floor_share, self.recover_step = floor_share, recover_step
        self.baseline = None        # the startup calibration (after the band)
        self.current = None         # the threshold in use
        self.note = ""              # why the last result was held up, or ""
        self.idle_s, self.max_failures, self.retry_s = idle_s, max_failures, retry_s
        self._forced = "startup"
        self._retry_at = None
        self._last_activity = None
        self._failures = 0

    def due(self, now):
        """The reason a calibration is due now, or None."""
        if self._forced:
            return self._forced
        if self._retry_at is not None and now >= self._retry_at:
            return "threshold out of band"
        if self._last_activity is not None and now - self._last_activity >= self.idle_s:
            return f"idle {self.idle_s:.0f}s"
        return None

    def calibrated(self, measured, now):
        """Record a finished calibration; return the threshold to use."""
        was_retry = self._retry_at is not None
        from_clips = "untranscribed" in str(self._forced or "")
        threshold = min(max(measured, self.low), self.high)
        self.note = ""
        if self.baseline is None:
            self.baseline = threshold
        elif from_clips and self.current is not None and threshold < self.current:
            floor = self.baseline * self.floor_share
            slow = self.current * (1.0 - self.recover_step)
            held = max(threshold, floor, slow)
            if held != threshold:
                self.note = (f"measured {measured:.0f}, held at {held:.0f} (floor {floor:.0f} = "
                             f"{self.floor_share:.0%} of startup {self.baseline:.0f}, "
                             f"step {self.recover_step:.0%})")
                threshold = held
                measured = threshold            # a held value is not out of band
        self.current = threshold
        self._forced = None
        self._failures = 0
        self._last_activity = now
        self._retry_at = (now + self.retry_s
                          if threshold != measured and not was_retry else None)
        return threshold

    def failed(self, now):
        """A calibration raised: keep the old threshold, retry when idle."""
        self._forced = None
        self._retry_at = None
        self._last_activity = now

    def heard(self, transcribed, now):
        """A clip ended. transcribed: True, False (no speech found) or None
        (recognizer/network error, which says nothing about the threshold)."""
        self._last_activity = now
        if transcribed is True:
            self._failures = 0
        elif transcribed is False:
            self._failures += 1
            if self._failures >= self.max_failures:
                self._forced = f"{self.max_failures} untranscribed clips"
                self._failures = 0


# ============================================================
# SPOKEN ANSWER BUDGET
# ============================================================
# Settings > Voice & Listening "How Mist speaks" (user_profile speech_level):
#   quiet  = answers are shown, not spoken (questions, confirmations, errors
#            and the Welcome home greeting still speak: they never come here
#            as answers),
#   brief  = an answer up to 15 words whole, else one short sentence (default),
#   normal = up to 30 words, else about two sentences,
#   full   = up to 60 words word for word, else about four sentences.
# Pure text in, text out: the FULL answer always stays in the chat and the
# answer panel; only what is said changes. Only whole sentences are said
# (REPLY_WORD_CAP / REPLY_SENTENCE_CAP). URLs, file paths and list items are
# never spoken below Full: a short pointer is said instead, and only when the
# answer is long enough to need it (POINTER_MIN_ANSWER_WORDS). Notices keep
# the older budget (SPEECH_WORD_BUDGET, _notice_parts).

import re as _re

SPEECH_LEVELS = ("quiet", "brief", "normal", "full")
SPEECH_LEVEL_DEFAULT = "brief"
SPEECH_LEVEL_KEY = "speech_level"                 # the user_profile row
SPEECH_WORD_BUDGET = {"brief": 20, "normal": 45}
SPEECH_LEVEL_HINT = "Full answers always appear on screen."
POINTER_LINKS = "I put the links on screen."
POINTER_LIST = "I put the list on screen."
POINTER_DETAILS = "The details are on screen."
CLAUSE_MIN_WORDS = 4          # a clause cut never leaves fewer words than this

# What kind of line is being said (Api.speak's ``kind``; logged as a label
# with the level and the word count, never the words).
SPEECH_KINDS = ("reply", "narration", "question", "confirmation", "error", "alert",
                "welcome-home", "briefing", "reminder", "research-ready", "job", "other")

# Answers (replies) while the full answer is on screen (the chat and the
# answer panel always show it): an answer within its level's word cap is said
# whole; a longer one is cut to a headline of whole sentences (never mid-
# sentence or mid-word), at most the level's sentence cap, skipping list,
# code, long-number, link and path sentences. Tuned from the real run logs
# (speech-report.md, Part B): Brief answers were 2-14 words, so Brief's cap
# keeps every one of those whole and holds a long answer to one short
# sentence; Normal about two sentences, Full about four. Quiet says no
# answers (only questions, confirmations, errors and alerts).
REPLY_WORD_CAP = {"quiet": 0, "brief": 15, "normal": 30, "full": 60}
REPLY_SENTENCE_CAP = {"quiet": 0, "brief": 1, "normal": 2, "full": 4}
# A headline's first sentence longer than its cap is still said whole when it
# is at most this many times the cap; longer, only POINTER_ANSWER is said.
HEADLINE_FIRST_SLACK = 1.5
POINTER_ANSWER = "The full answer is on screen."
# A pointer ("I put the links on screen.") is added only to an answer of at
# least this many words (or when nothing else would be said): a short answer
# is never made longer than itself by it (2026-12 logs: "said 9 of 7 words").
POINTER_MIN_ANSWER_WORDS = 10
# A sentence with a number of this many digits or more, or with more numbers
# than LONG_NUMBER_COUNT, is detail for the screen (a table read aloud), never
# a headline; one or two short numbers ("It's 42.") stay speakable.
LONG_NUMBER_DIGITS = 6
LONG_NUMBER_COUNT = 2

# Caps for the speak() kinds that must be heard but can still run long:
# errors, alerts and the Welcome home line. Whole sentences only; the first
# sentence is always said whole. Confirmations and questions are NEVER cut
# (a cut confirmation could hide what is being approved); reminders, the
# briefing and research-ready keep their own short forms.
KIND_WORD_CAP = {
    "error": {"quiet": 20, "brief": 20, "normal": 30, "full": 45},
    "alert": {"quiet": 20, "brief": 20, "normal": 30, "full": 45},
    "welcome-home": {"quiet": 20, "brief": 20, "normal": 35, "full": 50},
}

_ON_SCREEN_RX = _re.compile(r"(?i)\bon (?:the |your )?screen\b")

_URL_RX = _re.compile(r"(?i)\b(?:https?://|www\.)\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|"
                      r"edu|gov|co|ai|app|me|uk|de)(?:/\S*)?\b")
_PATH_RX = _re.compile(r"(?i)(?:\b[a-z]:[\\/]|\\\\[\w.$-]+\\|~[\\/]|%\w+%[\\/]|(?:^|\s)/[\w.-]+/[\w./-]+"
                       r"|\{(?:desktop|documents|downloads|home)\}[\\/])")
_ITEM_RX = _re.compile(r"^\s*(?:[-*\u2022\u25e6]|\d{1,2}[.)])\s+\S")
_INLINE_ITEMS_RX = _re.compile(r"(?:^|\s)\d{1,2}[.)]\s+\S")
_MARKUP_RX = _re.compile(r"\*\*|__|`+|^#+\s*", _re.M)
_SENTENCE_END_RX = _re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])")
_CLAUSE_RX = _re.compile(r"[,;:]\s|\s[-\u2013\u2014]\s|\s(?=(?:and|but|so|which|because|while|"
                         r"although|though|then)\s)")


def speech_level_from_saved(raw):
    """The saved level, or the default for anything missing or unknown."""
    value = str(raw or "").strip().lower()
    return value if value in SPEECH_LEVELS else SPEECH_LEVEL_DEFAULT


def _words(text):
    return len(str(text or "").split())


def _sentences(text):
    """(sentence, kind) pieces of ``text`` in order; kind is "text", "item"
    (a list line), "link" (holds a URL) or "path" (holds a file path)."""
    out = []
    for line in str(text or "").splitlines():
        line = _MARKUP_RX.sub("", line).strip()
        if not line:
            continue
        if _ITEM_RX.match(line):
            out.append((line, "link" if _URL_RX.search(line) else "item"))
            continue
        for piece in _SENTENCE_END_RX.split(line):
            piece = piece.strip()
            if not piece:
                continue
            kind = ("link" if _URL_RX.search(piece) else "path" if _PATH_RX.search(piece)
                    else "item" if len(_INLINE_ITEMS_RX.findall(piece)) >= 2 else "text")
            out.append((piece, kind))
    return out


def _close(sentence):
    """A sentence that ends like one (a lead-in's colon becomes a full stop)."""
    s = sentence.rstrip().rstrip(",;:-\u2013\u2014").rstrip()
    return s if s[-1:] in ".!?" else s + "."


def _clause_cut(sentence, budget):
    """The longest start of ``sentence`` that ends at a clause boundary and
    fits ``budget`` words (at least CLAUSE_MIN_WORDS); else its first
    ``budget`` words (no boundary to cut at)."""
    best = None
    for m in _CLAUSE_RX.finditer(sentence):
        head = sentence[:m.start()].strip()
        n = _words(head)
        if n > budget:
            break
        if n >= CLAUSE_MIN_WORDS:
            best = head
    if best is None:
        best = " ".join(sentence.split()[:budget])
    return _close(best)


def spoken_answer(text, level, short=None, kind="answer"):
    """What Mist says for an answer ``text`` at ``level`` ("" = nothing).
    ``short`` is the model's own spoken line (done's parameter), used instead
    of ``text`` when it has one that is not longer than ``text``; ``kind``
    "error" still speaks when quiet (at the brief cap). Full returns an
    answer within its cap unchanged."""
    return spoken_answer_parts(text, level, short=short, kind=kind)[0]


# The pointer sentence for what was left out of the speech ("" = nothing)
def _pointer_for(kinds):
    return (POINTER_LINKS if "link" in kinds else POINTER_LIST if "item" in kinds
            else POINTER_DETAILS if kinds & {"path", "code", "number"} else "")


# Whether a pointer may pad this answer (Part 2 rule: never a short answer,
# never one that already says its content is on screen)
def _pointer_allowed(text):
    return _words(text) >= POINTER_MIN_ANSWER_WORDS and not _ON_SCREEN_RX.search(text)


# The code in an answer: inline code spans and the lines of fenced blocks
def _code_bits(text):
    """(inline spans, fenced lines with the language tag), markup stripped
    like _sentences, so a sentence can be matched after its backticks go."""
    spans = [m.group(0).strip("`").strip() for m in _INLINE_CODE_RX.finditer(text)]
    lines = []
    for m in _FENCE_RX.finditer(text):
        body = m.group(0)[3:]
        body = body[:-3] if body.endswith(("```", "~~~")) else body
        for line in body.split("\n"):                     # the first: the language tag
            line = _MARKUP_RX.sub("", line).strip()
            if line:
                lines.append(line)
    return [s for s in spans if len(s) >= 2], lines


# A sentence's kind for a headline: code and long-number sentences are detail
def _headline_kind(sentence, kind, code=((), ())):
    """``kind`` from _sentences, or "code" (a dense code line, or one holding
    the answer's inline code or lying in its fenced block: ``code`` from
    _code_bits) or "number" (a long digit run, or more than
    LONG_NUMBER_COUNT numbers)."""
    if kind != "text":
        return kind
    spans, lines = code
    if (_is_code_line(sentence) or any(sentence in line for line in lines)
            or any(_re.search(r"(?<!\w)" + _re.escape(s) + r"(?!\w)", sentence) for s in spans)):
        return "code"
    numbers = _re.findall(r"\S*\d\S*", sentence)
    if (len(numbers) > LONG_NUMBER_COUNT
            or _re.search(r"\d{%d,}" % LONG_NUMBER_DIGITS, sentence)):
        return "number"
    return "text"


def spoken_answer_parts(text, level, short=None, kind="answer"):
    """spoken_answer's (said, used_model_line, pointer): whether the model's
    line was the source, and the pointer sentence appended ("" = none), so
    the log can say why ``said`` may hold more words than ``text``. The
    model line shortens the answer: one with more words than the answer is
    not used. ``kind``: "answer" (a reply; its full text is on screen: whole
    up to REPLY_WORD_CAP, else a headline of whole sentences), "error" (said
    even when quiet; whole sentences up to KIND_WORD_CAP["error"]) or
    "notice" (briefing, research-ready, jobs: their short form, unchanged)."""
    level = speech_level_from_saved(level)
    text = str(text or "").strip()
    if not text:
        return text, False, ""
    if kind == "notice":
        return _notice_parts(text, level, short)
    if level == "quiet":
        if kind != "error":
            return "", False, ""
        level = "brief"
    if kind == "error":
        cap_words, cap_sentences = KIND_WORD_CAP["error"][level], 0
    else:
        cap_words, cap_sentences = REPLY_WORD_CAP[level], REPLY_SENTENCE_CAP[level]
    if level == "full" and _words(text) <= cap_words:
        return text, False, ""                         # Full: a short answer word for word
    short = str(short or "").strip()
    if short and _words(short) > _words(text):
        short = ""
    source = short or text
    headline = _words(source) > cap_words
    code = _code_bits(source) if headline else ((), ())
    pieces = [(s, _headline_kind(s, k, code) if headline else k) for s, k in _sentences(source)]
    kinds = {k for _, k in pieces}
    if source is not text:
        kinds |= {k for _, k in _sentences(text)}     # the full answer's links/lists
    pointer = _pointer_for(kinds) if _pointer_allowed(text) else ""
    room = cap_words - _words(pointer)
    said = []
    for sentence, k in pieces:
        if k != "text":
            continue                                   # never spoken: detail for the screen
        if headline and cap_sentences and len(said) >= cap_sentences:
            break
        sentence = _close(sentence)
        n = _words(sentence)
        if sum(_words(s) for s in said) + n <= room:
            said.append(sentence)
            continue
        # Never cut mid-sentence: a first sentence over the room is said
        # whole (errors always; answers up to HEADLINE_FIRST_SLACK x cap).
        if not said and (kind == "error" or n <= cap_words * HEADLINE_FIRST_SLACK):
            said.append(sentence)
        break
    if not said and not pointer:                       # nothing else would be said
        pointer = _pointer_for(kinds) or (POINTER_ANSWER if headline else "")
    if (said and pointer and _words(" ".join(said)) + _words(pointer)
            > cap_words * HEADLINE_FIRST_SLACK):
        pointer = ""          # a first sentence over its room: never padded past the slack
    if pointer:
        said.append(pointer)
    return " ".join(said).strip(), bool(short), pointer


# Whole sentences of a line up to a word cap; the first sentence always whole
def whole_sentences(text, max_words):
    """``text`` (one spaced line) cut after the last whole sentence that fits
    ``max_words``; never mid-sentence or mid-word. Within the cap: as is."""
    text = " ".join(str(text or "").split())
    if not text or _words(text) <= max_words:
        return text
    said = []
    for piece in _SENTENCE_END_RX.split(text):
        piece = piece.strip()
        if not piece:
            continue
        if said and _words(" ".join(said)) + _words(piece) > max_words:
            break
        said.append(piece)
    return " ".join(said)


# A speak() line capped for its kind and level (errors, alerts, Welcome home)
def cap_for_kind(text, kind, level):
    """Whole sentences up to KIND_WORD_CAP[kind][level]; every other kind
    (confirmations and questions above all) is returned unchanged."""
    caps = KIND_WORD_CAP.get(kind)
    if not caps:
        return text
    return whole_sentences(text, caps[speech_level_from_saved(level)])


# Call a speech function with only the keyword arguments it accepts
def call_speech(fn, *args, **kwargs):
    """Stand-ins (tests, older engines) may not take ``kind`` or
    ``input_mode``: those keywords are dropped for them, never an error."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    if not any(p.kind == p.VAR_KEYWORD for p in params.values()):
        kwargs = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **kwargs)


# A notice's spoken form (briefing, research-ready, jobs): the budget as before
def _notice_parts(text, level, short=None):
    """The pre-headline rule, kept for notices: Quiet nothing, Full all, else
    whole sentences within SPEECH_WORD_BUDGET (a too-long first one cut at a
    clause), plus the pointer under the same padding rule as answers."""
    if level == "full":
        return text, False, ""
    if level == "quiet":
        return "", False, ""
    budget = SPEECH_WORD_BUDGET[level]
    short = str(short or "").strip()
    if short and _words(short) > _words(text):
        short = ""
    source = short or text
    pieces = _sentences(source)
    kinds = {k for _, k in pieces}
    if source is not text:
        kinds |= {k for _, k in _sentences(text)}
    pointer = _pointer_for(kinds) if _pointer_allowed(text) else ""
    if not any(k == "text" for _, k in pieces):
        pointer = _pointer_for(kinds)                  # nothing else would be said
    room = budget - (_words(pointer) if pointer else 0)
    said = []
    for sentence, k in pieces:
        if k != "text":
            continue                                   # never spoken: the pointer covers it
        sentence = _close(sentence)
        n = _words(sentence)
        used = sum(_words(s) for s in said)
        if used + n <= room:
            said.append(sentence)
            continue
        if not said:
            said.append(_clause_cut(sentence, max(CLAUSE_MIN_WORDS, room)))
        break
    if pointer:
        said.append(pointer)
    return " ".join(said).strip(), bool(short), pointer


# ============================================================
# NARRATION BUDGET
# ============================================================
# Everything Mist says that is not an answer, a question, a confirmation, an
# error or the Welcome home greeting is narration: a status line from an
# action handler ("Navigating to ...", "Browser closed"), the "On it."
# acknowledgement, the "Still working." heartbeat, "Resuming ...". The same
# speech level decides it (NarrationGate):
#   quiet  = never spoken,
#   brief  = only one start line ("On it.") of a task expected to be long,
#   normal = major steps only, at most one line per NARRATION_GAP_S, never
#            the same line twice in a task, cut to NARRATION_MAX_WORDS, and
#            a step's line only once it ran NARRATION_FAST_STEP_S,
#   full   = every line, word for word, as before.
# Below Full nothing Mist says carries a URL, a file path or a long
# identifier (speakable): the site name, the file name or a pointer to the
# screen is said instead. Narration is cut off by any more important line
# (NeuralTTS.cut_narration). Pure: text and numbers in, text out.

NARRATION_GAP_S = 8.0          # normal: at most one narration line this often
NARRATION_MAX_WORDS = 12       # normal: a narration line is cut to this
# Normal: a line an action says while it runs is held this long and said only
# if that action is still running then; a faster step stays silent (its line
# would only start once the step was already over). Clicks, keys and window
# ops finish well under it; launches, page loads and searches usually don't.
NARRATION_FAST_STEP_S = 1.5
ID_MAX_CHARS = 20              # a longer unbroken token is an identifier
POINTER_PAGE = "the page on screen"
POINTER_FILE = "the file on screen"
POINTER_ITEM = "the item on screen"

_SPEAK_URL_RX = _re.compile(r"(?i)\b(?:https?://|www\.)[^\s'\"<>]+|(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|"
                            r"org|net|io|dev|edu|gov|co|ai|app|me|uk|de|tv|be)\b(?:/[^\s'\"<>]*)?")
_PATH_START = (r"(?:\b[a-z]:[\\/]|\\\\|~[\\/]|%\w+%[\\/]|\{(?:desktop|documents|downloads|home)\}[\\/]"
               r"|(?<![\w.])/(?=[\w.-]+/))")
_QUOTED_PATH_RX = _re.compile(r"(?i)(?<=[\"'])" + _PATH_START + r"[^\"'\n]*(?=[\"'])")
# A folder name with a space ("C:\Users\me\Secret Plans\x.txt") continues the
# path when the next word carries a separator.
_SPEAK_PATH_RX = _re.compile(r"(?i)" + _PATH_START + r"[^\s'\"<>|]*(?:\s+[^\s'\"<>|\\/]+[\\/][^\s'\"<>|]*)*")
_ID_RX = _re.compile(r"[^\s'\"()\[\],;:!?]+")
_MIXED_ID_RX = _re.compile(r"^(?=.*\d)(?=.*[a-z])[\w=+-]{8,}$", _re.I)
_SUBDOMAINS = {"www", "m", "en", "mobile", "web", "app", "accounts", "mail"}
_SLD = {"co", "com", "org", "net", "ac", "gov", "edu"}


def site_name(url):
    """The site's name for speech: "https://en.wikipedia.org/wiki/X" ->
    "Wikipedia"; "" when no host can be read."""
    host = _re.sub(r"(?i)^[a-z]+://", "", str(url or "")).split("/")[0].split("?")[0]
    host = host.split("@")[-1].split(":")[0].strip(".").lower()
    labels = [x for x in host.split(".") if x]
    if len(labels) < 2:
        return ""
    labels = labels[:-1]                                   # the TLD
    if len(labels) > 1 and labels[-1] in _SLD:
        labels = labels[:-1]                               # co.uk, com.au
    name = next((x for x in reversed(labels) if x not in _SUBDOMAINS), labels[-1])
    return name[:1].upper() + name[1:] if name.isalpha() else ""


def _is_identifier(token):
    t = token.strip(".")
    return (len(t) > ID_MAX_CHARS or bool(_MIXED_ID_RX.match(t))
            or bool(_re.fullmatch(r"\d{7,}", t)))


def _file_name(path):
    name = _re.split(r"[\\/]", path.rstrip("\\/.,"))[-1]
    stem = name.rsplit(".", 1)[0] if "." in name[1:] else name
    stem = _re.sub(r"[_-]+", " ", stem).strip()
    if not stem or len(stem) > ID_MAX_CHARS or _is_identifier(stem.replace(" ", "")):
        return POINTER_FILE
    return stem


def speakable(text):
    """``text`` with every URL, file path and long identifier replaced by
    something worth saying (site name, file name or a screen pointer)."""
    text = str(text or "")
    if not text.strip():
        return ""
    text = _SPEAK_URL_RX.sub(lambda m: site_name(m.group(0)) or POINTER_PAGE, text)
    text = _QUOTED_PATH_RX.sub(lambda m: _file_name(m.group(0)), text)
    text = _SPEAK_PATH_RX.sub(lambda m: _file_name(m.group(0)), text)
    text = _ID_RX.sub(lambda m: POINTER_ITEM if _is_identifier(m.group(0)) else m.group(0), text)
    return " ".join(text.split())


class NarrationGate:
    """Decides one task's narration (reset() at each task start). decide()
    returns (what to say, label); "" = nothing. Labels (logged, content-free):
    full | said | start | quiet | brief | minor | repeat | rate."""

    def __init__(self, gap_s=NARRATION_GAP_S):
        self.gap_s = gap_s
        self._lock = threading.Lock()       # the heartbeat timer and the agent both narrate
        self.reset()

    def reset(self):
        with self._lock:
            self._last_at = None
            self._said = set()
            self._started = False

    def decide(self, *args, **kwargs):
        with self._lock:
            return self._decide(*args, **kwargs)

    def _decide(self, text, level, now, major=True, start=False, long_task=False, key=None):
        """``key`` names the step for the repeat rule (default: the line
        itself); ``start`` marks a task's opening line, which Brief says only
        when ``long_task``."""
        level = speech_level_from_saved(level)
        text = " ".join(str(text or "").split())
        if not text:
            return "", "empty"
        if level == "full":
            return text, "full"
        if level == "quiet":
            return "", "quiet"
        said = speakable(text)
        if _words(said) > NARRATION_MAX_WORDS:
            said = _clause_cut(said, NARRATION_MAX_WORDS)
        if level == "brief":
            if not (start and long_task) or self._started:
                return "", "brief"
            self._started = True
            self._last_at = now
            self._said.add(str(key or said).lower())
            return said, "start"
        if not major:
            return "", "minor"
        key = str(key or said).lower()
        if key in self._said:
            return "", "repeat"
        if self._last_at is not None and now - self._last_at < self.gap_s:
            return "", "rate"
        self._said.add(key)
        self._last_at = now
        if start:
            self._started = True
        return said, "said"


# ============================================================
# SPEECH SANITIZER
# ============================================================
# The last step before text reaches a voice: NeuralTTS.say/say_narration (so
# edge-tts and the pyttsx3 fallback alike), and first in Api.speak /
# speak_narration so the subtitle shows exactly what is said. The chat and
# the answer card never pass through it. General rules, no phrase lists:
#   dropped   markdown markers, list bullets, code blocks and inline code,
#             code-dense lines, HTML tags, emoji, citation marks [n], shell /
#             PowerShell variables, UUIDs, hashes, long hex / digit strings,
#             long letter+digit tokens; every link after the first,
#   replaced  the first link -> "a link", a path -> its file or folder name,
#             $5.00 -> 5 dollars, 50% -> 50 percent, & -> and, #3 -> number 3,
#             2 + 2 = 4 -> 2 plus 2 equals 4, C# -> C sharp,
#   dropped   every other lone symbol (never read by its name).
# Letters, digits and ordinary punctuation of any language pass unchanged; a
# text with nothing to clean only has its whitespace collapsed. Every pattern
# is bounded or anchored (no nested open repeats), the input is capped at
# CLEAN_MAX_CHARS, and clean_for_speech(clean_for_speech(x)) == clean_for_speech(x).

import unicodedata as _ud

CLEAN_MAX_CHARS = 20000            # nobody listens past this; keeps the work bounded
LINK_WORDS = "a link"              # said for the first link of a message
CODE_LINE_MIN_SYMBOLS = 4          # a line with this many code symbols ...
CODE_LINE_MIN_SHARE = 0.10         # ... making up this share of it is code: dropped
LONG_DIGITS = 9                    # an unbroken digit run this long is an id
HEX_MIN = 7                        # a hex run (letters and digits) this long is a hash
LONG_TOKEN = 20                    # a letter+digit token this long is an id / key

_CURRENCY = {"$": ("dollar", "dollars", "cent", "cents"),
             "\u20ac": ("euro", "euros", "cent", "cents"),
             "\u00a3": ("pound", "pounds", "penny", "pence"),
             "\u00a5": ("yen", "yen", "", "")}
_SCALE = {"k": "thousand", "m": "million", "b": "billion", "bn": "billion",
          "thousand": "thousand", "million": "million", "billion": "billion",
          "trillion": "trillion"}
_MATH_WORDS = {"+": "plus", "=": "equals", "*": "times", "\u00d7": "times",
               "\u00f7": "divided by", "<": "less than", ">": "greater than",
               "\u2264": "at most", "\u2265": "at least"}
_KEEP_SYMBOLS = "\u00b0"           # degrees: voices say it well
_DROP_PUNCT = "\u2022\u25e6\u25aa\u2023\u2043\u00b6\u2020\u2021"   # bullets, pilcrow, daggers

_FENCE_RX = _re.compile(r"(?:```|~~~).*?(?:```|~~~|\Z)", _re.S)
_INLINE_CODE_RX = _re.compile(r"`[^`\n]*`")
_TAG_RX = _re.compile(r"</?[A-Za-z][^<>\n]{0,200}>")
_MD_IMAGE_RX = _re.compile(r"!\[[^\]\n]{0,200}\]\([^)\s]{0,500}\)")
_MD_LINK_RX = _re.compile(r"\[([^\]\n]{1,200})\]\([^)\s]{0,500}\)")
_CITE_RX = _re.compile(r"\[\d{1,3}(?:\s?[,\u2013-]\s?\d{1,3}){0,5}\]")
_LINE_QUOTE_RX = _re.compile(r"^\s{0,3}(?:>\s?){1,6}")
_LINE_HEAD_RX = _re.compile(r"^\s{0,3}#{1,6}\s+")
_LINE_BULLET_RX = _re.compile(r"^\s*[-*+\u2022\u25e6\u25aa\u2023\u2043\u00b7]\s+")
_LINK_RX = _re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]{1,15}://|www\.)[^\s<>\"'`]+"
                       r"|(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|edu|gov|co|ai|app|"
                       r"me|uk|de|tv|be)/[^\s<>\"'`]*")
_REL_PATH_RX = _re.compile(r"(?i)(?<![\w./\\:-])(?:[\w.-]+[\\/])+[\w.-]*\.[a-z][a-z0-9]{0,4}\b")
_SHELL_VAR_RX = _re.compile(r"(?i)\$env:[a-z_]\w*|\$\{[^}\s]{1,64}\}|\$\([^)\n]{0,200}\)"
                            r"|\$[a-z_]\w*(?::[a-z_]\w*)?|%[a-z_]\w*%")
_CODE_CHAR_RX = _re.compile(r"[{}\[\]<>=;|\\`^~]|\$(?![\d\s])")
_ARROW_RX = _re.compile(r"-+>|=+>|<-+|<=+(?![\d\s])")
_MONEY_RX = _re.compile(r"(?i)([$\u20ac\u00a3\u00a5])\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![\d.]\d)"
                        r"(?:\s?(bn|k|m|b|thousand|million|billion|trillion)\b)?")
_MONEY_AFTER_RX = _re.compile(r"(\d(?:[\d,.]{0,20}\d)?)\s?([$\u20ac\u00a3\u00a5])(?!\w)")
_PERCENT_RX = _re.compile(r"(\d)\s?%")
_UUID_RX = _re.compile(r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
_HEX_RX = _re.compile(r"(?i)\b(?:0x)?(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{%d,}\b" % HEX_MIN)
_DIGITS_RX = _re.compile(r"\b\d{%d,}\b" % LONG_DIGITS)
_TOKEN_RX = _re.compile(r"\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{%d,}" % LONG_TOKEN)
_EMOJI = (r"\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\u2190-\u21FF"
          r"\u25A0-\u25FF")
_EMOJI_MOD = r"\ufe0e\ufe0f\U0001F3FB-\U0001F3FF\U000E0020-\U000E007F"
_KEYCAP_RX = _re.compile(r"([0-9#*])\ufe0f?\u20e3")
_EMOJI_RX = _re.compile("[" + _EMOJI + "][" + _EMOJI_MOD + "]*(?:\u200d[" + _EMOJI + "]["
                        + _EMOJI_MOD + "]*)*")
_INVISIBLE_RX = _re.compile("[\u200b\u00ad\ufeff\u2060\ufe0e\ufe0f\U000E0020-\U000E007F"
                            "\x00-\x08\x0b-\x1f\x7f]")
_AMP_RX = _re.compile(r"\s*&(?:amp;)?\s*")
_NUMBER_SIGN_RX = _re.compile(r"#\s?(?=\d)")
_SHARP_RX = _re.compile(r"(?<=\b[A-Ga-g])#(?![\w#])")
_MATH_RX = _re.compile("(\\d)\\s?([+=*\u00d7\u00f7<>\u2264\u2265])\\s?(?=-?\\d)")
_FLAG_RX = _re.compile(r"(?<![\w-])--(?=[A-Za-z])")
_LONE_RX = _re.compile(r"[\\*_#^`|~{}\[\]<>=+$%&]|(?<!\d)/|/(?!\d)|(?<!\w)@|@(?!\w)")
_EMPTY_PARENS_RX = _re.compile(r"[(\[]\s*[)\]]")
_SPACE_PUNCT_RX = _re.compile(r"\s+([.,;:!?)])")
_OPEN_SPACE_RX = _re.compile(r"\(\s+")
_PUNCT_RUN_RX = _re.compile(r"([,;:])(?:\s*[,;:])+")
_COMMA_STOP_RX = _re.compile(r"[,;:]\s*(?=[.!?])")
_STOP_COMMA_RX = _re.compile(r"([.!?])\s*[,;:]+")
_LEAD_PUNCT_RX = _re.compile(r"^[\s,;:.!?)-]+")


# -- money and connectors in words --------------------------------------------

def _money_words(m):
    """One "$5.50" / "\u00a33 million" match in words: "5 dollars and 50 cents"."""
    one, many, cent, cents = _CURRENCY[m.group(1)]
    whole, frac, scale = m.group(2), m.group(3) or "", (m.group(4) or "").lower()
    if scale:
        amount = whole + ("." + frac if frac and int(frac) else "")
        return f"{amount} {_SCALE[scale]} {many}"
    out = f"{whole} {one if whole == '1' else many}"
    frac = (frac + "0")[:2] if frac else ""
    if frac and int(frac) and cent:
        out += f" and {int(frac)} {cent if int(frac) == 1 else cents}"
    return out


def _money_after_words(m):
    """A number followed by its currency sign ("5 \u20ac"): "5 euros"."""
    one, many = _CURRENCY[m.group(2)][:2]
    return f"{m.group(1)} {one if m.group(1) == '1' else many}"


def _math_words(m):
    """An operator between two numbers in words: "2+2" -> "2 plus 2 "."""
    return f"{m.group(1)} {_MATH_WORDS[m.group(2)]} "


# -- one line ------------------------------------------------------------------

def _is_code_line(line):
    """True when a line is dense with code symbols (braces, =, ;, $var ...)."""
    found = len(_CODE_CHAR_RX.findall(line))
    if found < CODE_LINE_MIN_SYMBOLS:
        return False
    size = len(line) - line.count(" ")
    return size > 0 and found / size >= CODE_LINE_MIN_SHARE


def _drop_symbols(text):
    """Emoji, invisible marks and every symbol (Unicode S*) but the kept ones
    become spaces; ordinary punctuation and letters of any script stay."""
    text = _KEYCAP_RX.sub(r"\1", text)
    text = _EMOJI_RX.sub(" ", text)
    text = _INVISIBLE_RX.sub("", text)
    if text.isascii():
        return text
    return "".join(" " if (c in _DROP_PUNCT or (_ud.category(c)[0] == "S"
                                                 and c not in _KEEP_SYMBOLS))
                   else c for c in text)


def _clean_line(line, links):
    """One line cleaned for speech; ``links`` (a one-item list) counts the
    links already replaced in this message. Returns (text, is_block_item)."""
    block = False
    line = _LINE_QUOTE_RX.sub("", line)
    for rx in (_LINE_HEAD_RX, _LINE_BULLET_RX):
        if rx.match(line):
            line, block = rx.sub("", line, count=1), True
    if line.lstrip().startswith("|"):
        cells = line.strip().strip("|").split("|")          # a table row: its cells
        line, block = ", ".join(x.strip() for x in cells if x.strip()), True
    line = _INLINE_CODE_RX.sub(" ", line)
    line = _TAG_RX.sub(" ", line)
    line = _MD_IMAGE_RX.sub(" ", line)
    line = _MD_LINK_RX.sub(r"\1", line)
    line = _CITE_RX.sub(" ", line)

    def _link(m):
        url = m.group(0)
        tail = url[len(url.rstrip(".,;:!?)]")):]
        links[0] += 1
        return (LINK_WORDS if links[0] == 1 else "") + tail
    line = _LINK_RX.sub(_link, line)
    line = _QUOTED_PATH_RX.sub(lambda m: _file_name(m.group(0)), line)
    line = _SPEAK_PATH_RX.sub(lambda m: _file_name(m.group(0)), line)
    line = _REL_PATH_RX.sub(lambda m: _file_name(m.group(0)), line)
    if _is_code_line(line):
        return "", block
    line = _SHELL_VAR_RX.sub(" ", line)
    line = _MONEY_RX.sub(_money_words, line)
    line = _MONEY_AFTER_RX.sub(_money_after_words, line)
    line = _PERCENT_RX.sub(r"\1 percent", line)
    line = _UUID_RX.sub(" ", line)
    line = _HEX_RX.sub(" ", line)
    line = _DIGITS_RX.sub(" ", line)
    line = _TOKEN_RX.sub(" ", line)
    line = _ARROW_RX.sub(" ", line)
    line = _AMP_RX.sub(" and ", line)
    line = _SHARP_RX.sub(" sharp", line)
    line = _NUMBER_SIGN_RX.sub("number ", line)
    line = _MATH_RX.sub(_math_words, line)
    line = _FLAG_RX.sub("", line)
    line = _drop_symbols(line)
    line = _LONE_RX.sub(" ", line)
    line = _EMPTY_PARENS_RX.sub(" ", line)
    line = " ".join(line.split())
    if not any(c.isalnum() for c in line):
        return "", block
    return line, block


def _tidy(text):
    """Punctuation left orphaned by what was dropped ("word , ." -> "word.")."""
    text = _SPACE_PUNCT_RX.sub(r"\1", text)
    text = _OPEN_SPACE_RX.sub("(", text)
    text = _PUNCT_RUN_RX.sub(r"\1", text)
    text = _COMMA_STOP_RX.sub("", text)
    text = _STOP_COMMA_RX.sub(r"\1", text)
    text = _LEAD_PUNCT_RX.sub("", text)
    return " ".join(text.split())


# Clean one message for the voice (see SPEECH SANITIZER above).
def clean_for_speech(text):
    """``text`` as it should be SPOKEN: markdown, code, emoji, links, paths,
    shell variables, hashes and lone symbols dropped or put into words (see
    SPEECH SANITIZER). "" when nothing speakable remains. Pure and
    idempotent; ordinary sentences in any language come back unchanged
    (whitespace collapsed)."""
    text = str(text or "")
    if not text.strip():
        return ""
    if len(text) > CLEAN_MAX_CHARS:
        text = text[:CLEAN_MAX_CHARS].rsplit(None, 1)[0]
    plain = " ".join(text.split())
    text = _FENCE_RX.sub("\n", text)
    links, parts = [0], []
    for raw in text.splitlines():
        line, block = _clean_line(raw, links)
        if not line:
            continue
        if block and line[-1].isalnum():
            line += "."                       # a list item / heading ends like a sentence
        parts.append(line)
    out = " ".join(parts)
    if out == plain:
        return out                            # nothing was cleaned: leave it exactly
    out = _tidy(out)
    return out if any(c.isalnum() for c in out) else ""
