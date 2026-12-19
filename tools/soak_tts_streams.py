"""
tools/soak_tts_streams.py -- crash soak for the speech stream double-close bug.

The 2026-12-18 crash (D:\\narration-cut-report.md): a confirmation's
cut_narration() called sounddevice's global stop() while the TTS thread's
sd.wait() closed the same PortAudio stream: two Pa_CloseStream calls at once,
a heap corruption (exit code 0xC0000374 = -1073740940). core/tts.py now plays
each line on its own stream that only the TTS thread closes.

This script starts the REAL NeuralTTS code in a SEPARATE child process with
real sounddevice and real PortAudio, but:
  - no network: edge_tts is replaced (in sys.modules, before core.tts loads)
    by a stand-in whose Communicate.stream() returns a generated all-zero WAV,
    so the output is silence; everything after synthesis (soundfile decode,
    playback, cut, interrupt, close) is the real code;
  - no pywebview, no microphone, no pyttsx3 (the fallback is marked failed,
    so a failed line is counted as dropped instead of spoken by SAPI).
The child runs these threads for --seconds, each step with 0-30 ms jitter:
  speaker      say_narration() short lines back to back (keeps 1-3 queued)
  cutter       cut_narration() at random moments
  confirmer    say() a new line right after each cut (like a confirmation)
  interrupter  interrupt() at random moments
The parent fails the run on a non-zero exit (0xC0000374 named), a hang past
the time limit, dropped lines, a child that did not drain, or growth of the
real crash.log (config.crash_log_dir(), normally ~/MistAI/crash.log). The
child's own faulthandler log goes to its temp folder, never the real one.
Output is counts only.

Usage (from the repo root, a normal shell):
  python tools/soak_tts_streams.py --seconds 120
  python tools/soak_tts_streams.py --seconds 120 --old            # pre-fix tts.py from git
  python tools/soak_tts_streams.py --seconds 60 --tts-path C:\\x\\tts.py
Plays silence through the default output device. Exit code 0 = PASS.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The commit whose core/tts.py is the pre-fix code (sd.play / sd.wait / sd.stop).
OLD_REV_DEFAULT = "947f2ab"
HEAP_CORRUPTION = 0xC0000374          # -1073740940 as a signed 32-bit code
HANG_GRACE_S = 45.0                    # the child may take this long past --seconds
JITTER_MAX_S = 0.030
SAMPLE_RATE = 24000                    # edge-tts's own rate
LINE_SECONDS = (0.12, 0.2, 0.3, 0.45, 0.6)
TTS_LABEL_RX = re.compile(r"^\[TTS\] ([A-Za-z ,'!-]+)")


# ============================================================
# CHILD: THE REAL SPEECH CODE UNDER LOAD
# ============================================================

# Silent WAV bytes for each line length (int16 zeros)
def _silent_wavs():
    import io

    import numpy as np
    import soundfile as sf

    out = []
    for secs in LINE_SECONDS:
        buf = io.BytesIO()
        sf.write(buf, np.zeros(int(SAMPLE_RATE * secs), dtype="int16"), SAMPLE_RATE,
                 format="WAV", subtype="PCM_16")
        out.append(buf.getvalue())
    return out


# A stand-in edge_tts module: Communicate.stream() yields one silent WAV
def _fake_edge_tts(wavs, rng, rng_lock):
    import asyncio
    import types

    mod = types.ModuleType("edge_tts")

    class Communicate:
        def __init__(self, text, voice, connect_timeout=None, **extra):
            self.text = text

        # One audio chunk after a short "network" delay (0-30 ms)
        async def stream(self):
            with rng_lock:
                delay = rng.uniform(0.0, JITTER_MAX_S)
                data = rng.choice(wavs)
            await asyncio.sleep(delay)
            yield {"type": "audio", "data": data}

    mod.Communicate = Communicate
    return mod


# Load core/tts.py, or another copy of it, as a module of the core package
def _load_tts(path):
    import importlib.util

    if not path:
        import core.tts as mod

        return mod
    spec = importlib.util.spec_from_file_location("core._soak_tts", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# An Event that counts set() calls: each one is a line starting to play
class _CountingEvent(threading.Event):
    def __init__(self):
        super().__init__()
        self.count = 0
        self._count_lock = threading.Lock()

    # Count, then set as usual
    def set(self):
        with self._count_lock:
            self.count += 1
        super().set()


# Run the soak in this (child) process; returns the process exit code
def child_main(seconds, tts_path, seed, crash_dir):
    import random

    sys.path.insert(0, REPO)
    from core import config

    if crash_dir:
        config.enable_crash_log(folder=crash_dir)
    rng = random.Random(seed)
    rng_lock = threading.Lock()
    sys.modules["edge_tts"] = _fake_edge_tts(_silent_wavs(), rng, rng_lock)
    tts_mod = _load_tts(tts_path)
    if not tts_mod.EDGE_TTS_AVAILABLE or tts_mod.sd is None:
        print("[Soak] sounddevice/soundfile not importable")
        return 4

    # Count sounddevice's global stop() from a cutting thread (the old
    # code's cut; 0 for the fixed code). A pass-through wrapper: behaviour unchanged.
    sd_mod = tts_mod.sd
    real_stop = sd_mod.stop
    stop_calls = [0]

    # Count calls from other threads than TTS (sd.play's own stop() runs on
    # TTS), then call sounddevice's own stop()
    def counting_stop(*args, **kwargs):
        if threading.current_thread().name != "TTS":
            stop_calls[0] += 1
        return real_stop(*args, **kwargs)

    sd_mod.stop = counting_stop

    tts = tts_mod.NeuralTTS()
    tts._engine_failed = True            # never the pyttsx3 (SAPI) fallback
    tts._fallback_warned = True
    playing = _CountingEvent()
    tts._sounddevice_playing = playing

    stop = threading.Event()
    cut_done = threading.Event()
    counts = {"queued": 0, "cuts": 0, "lines_cut": 0, "interrupts": 0,
              "confirmations": 0, "errors": 0}
    counts_lock = threading.Lock()

    # Random number from the shared generator (thread-safe)
    def rand(a, b):
        with rng_lock:
            return rng.uniform(a, b)

    # The 0-30 ms jitter before each step
    def jitter():
        time.sleep(rand(0.0, JITTER_MAX_S))

    # Add to one counter
    def bump(key, n=1):
        with counts_lock:
            counts[key] += n

    # Lines waiting or playing (NeuralTTS's own count)
    def outstanding():
        with tts._cv:
            return tts._outstanding

    # Wrap a thread body: an exception is counted, never silent
    def guarded(fn):
        def run():
            try:
                fn()
            except Exception as e:
                bump("errors")
                print(f"[Soak] thread error ({type(e).__name__})")
        return run

    # Thread: narration lines back to back
    def speaker():
        n = 0
        while not stop.is_set():
            jitter()
            if outstanding() < 3:
                n += 1
                tts.say_narration(f"Working on step {n % 7 + 1}.")
                bump("queued")
            time.sleep(rand(0.005, 0.04))

    # Thread: cut_narration at random moments, then tell the confirmer
    def cutter():
        while not stop.wait(rand(0.03, 0.35)):
            jitter()
            bump("lines_cut", tts.cut_narration())
            bump("cuts")
            cut_done.set()

    # Thread: a new spoken line right after each cut (like a confirmation)
    def confirmer():
        while not stop.is_set():
            if not cut_done.wait(0.2):
                continue
            cut_done.clear()
            jitter()
            tts.say("Do you want me to go ahead?")
            bump("confirmations")

    # Thread: interrupt at random moments (Talk press, Stop)
    def interrupter():
        while not stop.wait(rand(0.1, 0.8)):
            jitter()
            tts.interrupt()
            bump("interrupts")

    threads = [threading.Thread(target=guarded(fn), daemon=True, name=fn.__name__)
               for fn in (speaker, cutter, confirmer, interrupter)]
    t0 = time.monotonic()
    for t in threads:
        t.start()
    stop.wait(seconds)
    stop.set()
    for t in threads:
        t.join(5.0)
    alive = sum(1 for t in threads if t.is_alive())
    tts.interrupt()
    drained = tts.wait_until_done(timeout=15.0)
    left_open = getattr(tts, "_playback", None) is not None
    stats = dict(counts, spoken=playing.count, dropped=getattr(tts, "dropped", 0),
                 sd_stop_calls=stop_calls[0],
                 seconds=round(time.monotonic() - t0, 1), drained=bool(drained),
                 stream_left_open=bool(left_open), threads_stuck=alive, seed=seed)
    print("SOAK_STATS " + json.dumps(stats))
    sys.stdout.flush()
    return 0 if drained and not alive else 3


# ============================================================
# PARENT: RUN AND JUDGE THE CHILD
# ============================================================

# Size of a file in bytes, or -1 when it does not exist
def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


# The real crash.log the app writes (Mist's data folder)
def real_crash_log():
    sys.path.insert(0, REPO)
    from core import config

    return os.path.join(config.crash_log_dir(), "crash.log")


# Write core/tts.py as it was at ``rev`` into ``folder``; the file path
def old_tts_from_git(rev, folder):
    src = subprocess.run(["git", "show", f"{rev}:core/tts.py"], cwd=REPO,
                         capture_output=True, check=True).stdout
    path = os.path.join(folder, "tts_prefix.py")
    with open(path, "wb") as f:
        f.write(src)
    return path


# The run's verdict from its exit, stats and crash.log check: (ok, label)
def verdict(returncode, timed_out, stats, crash_grew):
    """Pure. returncode may be Windows' unsigned DWORD or a signed value."""
    if timed_out:
        return False, "hang (killed after the time limit)"
    code = (returncode or 0) & 0xFFFFFFFF
    if code == HEAP_CORRUPTION:
        return False, "crash: heap corruption (0xC0000374)"
    if code:
        return False, f"exit code 0x{code:08X}"
    if not stats:
        return False, "no stats line from the child"
    if crash_grew:
        return False, "the real crash.log grew"
    problems = [name for name, bad in (
        ("dropped lines", stats.get("dropped", 0)),
        ("thread errors", stats.get("errors", 0)),
        ("not drained", not stats.get("drained", False)),
        ("stream left open", stats.get("stream_left_open", False)),
        ("threads stuck", stats.get("threads_stuck", 0))) if bad]
    if problems:
        return False, ", ".join(problems)
    return True, "ok"


# Count the child's [TTS] log lines by their fixed label
def tts_label_counts(text):
    out = {}
    for line in text.splitlines():
        m = TTS_LABEL_RX.match(line.strip())
        if m:
            label = m.group(1).strip()
            out[label] = out.get(label, 0) + 1
    return out


# Start one child soak and judge it; returns a result dict (counts only)
def run_soak(seconds, tts_path=None, seed=None, keep=False):
    seed = int(time.time() * 1000) % 1_000_000 if seed is None else seed
    tmp = tempfile.mkdtemp(prefix="mist_soak_")
    real_log = real_crash_log()
    before = _size(real_log)
    env = dict(os.environ)
    env["MISTAI_DB_PATH"] = os.path.join(tmp, "memory.db")   # nothing touches ~/MistAI
    env.pop("MISTAI_BISECT_NO_CUT_STOP", None)
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [sys.executable, os.path.abspath(__file__), "--child", "--seconds", str(seconds),
           "--seed", str(seed), "--crash-dir", tmp]
    if tts_path:
        cmd += ["--tts-path", tts_path]
    t0 = time.monotonic()
    timed_out, out, code = False, "", None
    try:
        p = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=seconds + HANG_GRACE_S)
        out, code = (p.stdout or "") + (p.stderr or ""), p.returncode
    except subprocess.TimeoutExpired as e:
        timed_out = True
        out = (e.stdout or "") if isinstance(e.stdout, str) else ""
    wall = time.monotonic() - t0
    stats = None
    for line in out.splitlines():
        if line.startswith("SOAK_STATS "):
            stats = json.loads(line[len("SOAK_STATS "):])
    after = _size(real_log)
    crash_grew = after > before and after != -1
    child_log = os.path.join(tmp, "crash.log")
    child_text = ""
    try:
        with open(child_log, encoding="utf-8", errors="replace") as f:
            child_text = f.read()
    except OSError:
        pass
    ok, label = verdict(code, timed_out, stats, crash_grew)
    result = {"ok": ok, "verdict": label, "seconds": seconds, "wall_s": round(wall, 1),
              "exit_code": None if code is None else code & 0xFFFFFFFF,
              "stats": stats or {}, "real_crash_log_grew": crash_grew,
              "child_fatal_exceptions": child_text.count("Windows fatal exception"),
              "tts_labels": tts_label_counts(out), "seed": seed,
              "old_code": bool(tts_path), "kept_folder": ""}
    if ok and not keep:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        result["kept_folder"] = tmp
    return result


# One line of counts for the console
def summary_line(r):
    s = r["stats"]
    code = "none" if r["exit_code"] is None else f"0x{r['exit_code']:08X}"
    return (f"[Soak] {'PASS' if r['ok'] else 'FAIL'} ({r['verdict']}): "
            f"{s.get('seconds', r['wall_s'])}s, spoken {s.get('spoken', '?')}, "
            f"queued {s.get('queued', '?')}, cuts {s.get('cuts', '?')} "
            f"(lines cut {s.get('lines_cut', '?')}), interrupts {s.get('interrupts', '?')}, "
            f"confirmations {s.get('confirmations', '?')}, dropped {s.get('dropped', '?')}, "
            f"sd.stop calls {s.get('sd_stop_calls', '?')}, "
            f"exit {code}, child fatal exceptions {r['child_fatal_exceptions']}, "
            f"real crash.log grew: {'yes' if r['real_crash_log_grew'] else 'no'}")


# Command line: parent by default, --child inside the soak process
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--tts-path", default="", help="a tts.py copy to soak instead of core/tts.py")
    ap.add_argument("--old", action="store_true", help="soak the pre-fix core/tts.py from git")
    ap.add_argument("--old-rev", default=OLD_REV_DEFAULT)
    ap.add_argument("--repeat", type=int, default=1, help="runs in a row (stops at the first FAIL"
                    " unless --keep-going)")
    ap.add_argument("--keep-going", action="store_true")
    ap.add_argument("--json", action="store_true", help="print each result as JSON too")
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--crash-dir", default="", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.child:
        return child_main(a.seconds, a.tts_path, a.seed if a.seed is not None else 0,
                          a.crash_dir)
    tts_path, holder = a.tts_path, ""
    if a.old:
        holder = tempfile.mkdtemp(prefix="mist_soak_old_")
        tts_path = old_tts_from_git(a.old_rev, holder)
        with open(tts_path, encoding="utf-8", errors="replace") as f:
            if "sd.stop(" not in f.read():
                print(f"[Soak] note: tts.py at {a.old_rev} has no sd.stop() call (already fixed?)")
    print(f"[Soak] {'old' if tts_path else 'current'} tts.py, {a.seconds:g}s x {a.repeat}")
    fails = 0
    for i in range(a.repeat):
        r = run_soak(a.seconds, tts_path or None, seed=None if a.seed is None else a.seed + i)
        print(summary_line(r) + (f" [run {i + 1}/{a.repeat}]" if a.repeat > 1 else ""))
        if a.json:
            print(json.dumps(r))
        if r["kept_folder"]:
            print(f"[Soak] child folder kept: {r['kept_folder']}")
        if not r["ok"]:
            fails += 1
            if not a.keep_going:
                break
    if holder:
        shutil.rmtree(holder, ignore_errors=True)
    if a.repeat > 1:
        print(f"[Soak] {fails} of {i + 1} run(s) failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
