"""
tools/ui_smoke.py — opt-in check that the real page starts in real WebView2.

    python tools/ui_smoke.py                 # both modes: dev, then build
    python tools/ui_smoke.py --flags build   # one mode (dev | build)

Not part of pytest or CI. Windows only; needs pywebview and the Edge WebView2
runtime (what the app itself needs). No microphone, no Node, no network:

- memory/tasks/tool stats go to a throwaway SQLite file (MISTAI_DB_PATH),
  seeded with user_gender=female and an old picker value model=mistral
  (ignored: Nova runs, and the row is left as it was);
- Api.check_api_status is stubbed at class level (so pywebview still exposes
  it); no LLM request is made;
- the page is a copy of ui/html.py's HTML with an error-capture snippet added
  (the repo file is not touched), in a HIDDEN window in private mode, so
  nothing shows on screen and no WebView2 storage folder is left behind;
- at the end the tool closes the Api's database connections and removes only
  the mist_ui_smoke_* temp folder it created (if that fails it prints the path).

Each mode also checks the under-orb push-to-talk button: Api.push_to_talk
is stubbed on the class (no mic) to send the real notifications of a press
that heard nothing, and the page must show "Listening...", then the note,
then its normal status; the listening switch and chip must be off at startup. A
voice turn then goes through the real Api._voice_ask (ask_mistai stubbed on
the instance) and must show the heard words with the mic, the reply and the
step count, as text. "Add facts about me" (Settings popup, the throwaway
database of this run) must save one typed fact and show "Saved 1 fact.".

Modes. "dev" is this source run. "build" acts as a release build: the real
Api.get_ui_flags runs with sys.frozen set for that call only (pywebview reads
sys.frozen to find its WebView2 DLL, so it is not set process-wide) and with
MISTAI_DEV unset. Each mode presses Save in the API modal with an empty key:
a dev run switches the route (set_api_mode), a build never does.

Building the real Api starts its usual local background threads (TTS worker,
screen buffer, file watcher), so each mode runs in its own process and ends
with os._exit.

Prints PASS/FAIL per check; exit code 0 when all pass, 1 otherwise.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

WAIT_SECONDS = 10
TMP_PREFIX = "mist_ui_smoke_"
MODES = ("dev", "build")
SEED = {"user_gender": "female", "model": "mistral"}

_CAPTURE = """<script>window.__smokeErrors=[];
window.addEventListener('error',e=>__smokeErrors.push('error: '+e.message));
window.addEventListener('unhandledrejection',e=>__smokeErrors.push(
  'unhandled rejection: '+((e.reason&&e.reason.message)||e.reason)));
const __consoleError=console.error;
console.error=(...a)=>{__smokeErrors.push('console.error: '+a.map(String).join(' '));
  __consoleError.apply(console,a);};
</script>"""

_STATE = """JSON.stringify({
  online: document.getElementById('online-text').textContent,
  modelControl: !!(document.getElementById('sel-model')||document.getElementById('model-note')),
  modelWords: (()=>{const b=document.body.cloneNode(true);
    b.querySelectorAll('script,style').forEach(e=>e.remove());
    return (b.textContent.match(/(nova|flux|sage|cohere|gemini|mistral|model)/gi)||[]);})(),
  gender: document.getElementById('sel-gender').value,
  backendRow: getComputedStyle(document.getElementById('backend-row')).display,
  errors: window.__smokeErrors || ['capture snippet missing']})"""

_PTT_STATE = """JSON.stringify({
  text: document.getElementById('mist-status-text').textContent,
  active: document.getElementById('btn-ptt').classList.contains('active'),
  label: document.getElementById('btn-ptt').nextElementSibling.textContent,
  wakeLabel: document.getElementById('sw-wake').previousElementSibling.querySelector('.set-name').textContent,
  chip: document.getElementById('listen-chip-text').textContent,
  wakeOn: document.getElementById('sw-wake').classList.contains('on'),
  oldWakeButton: !!document.getElementById('ctrl-wake')})"""

_CHAT = """JSON.stringify(Array.from(document.querySelectorAll('#chat > *')).slice(-4).map(m=>({
  cls: m.className, text: m.textContent,
  marker: m.classList.contains('voice') ? getComputedStyle(m,'::before').content : ''})))"""

# A voice turn with a quote, an apostrophe and a script tag in it.
VOICE_HEARD = """open "notes" it's </script><script>window.__x=1</script>"""
VOICE_REPLY = 'Opened "notes" <b>bold</b>'
CONFIRM_Q = 'Send "<b>hi</b>" to Ada on Discord?'
_CONFIRM = """(()=>{const b=Array.from(document.querySelectorAll('#chat .confirm')).pop();
return JSON.stringify({question: b ? b.firstChild.textContent : null,
  buttons: b ? Array.from(b.querySelectorAll('.confirm-buttons button')).map(x => x.textContent) : []});
})()"""

# Press Save with an empty key and the box ticked (the page's default).
_PRESS_SAVE = """window.__saveDone=false;
document.getElementById('apiKeyInput').value='';
document.getElementById('useBackend').checked=true;
saveAPIKey().then(()=>{window.__saveDone=true;});"""


def _run_both():
    """Each mode in its own process: pywebview starts once per process."""
    codes = []
    for mode in MODES:
        print(f"== {mode} ==", flush=True)
        child = subprocess.run([sys.executable, os.path.abspath(__file__), "--flags", mode])
        codes.append(child.returncode)
    print("ui_smoke:", "all modes passed" if not any(codes) else
          "FAILED in " + ", ".join(m for m, c in zip(MODES, codes) if c))
    return 0 if not any(codes) else 1


def _close_databases(*owners):
    for owner in owners:
        for attr in ("conn", "_conn"):
            conn = getattr(owner, attr, None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def _remove_own_folder(path):
    """Remove only the folder this run created under the temp directory."""
    real = os.path.realpath(path)
    if (os.path.dirname(real) != os.path.realpath(tempfile.gettempdir())
            or not os.path.basename(real).startswith(TMP_PREFIX)):
        print(f"NOTE  not removing unexpected folder: {path}")
        return
    try:
        shutil.rmtree(real)
    except OSError as e:
        print(f"NOTE  could not remove the temp folder {path} ({type(e).__name__})")


def main_mode(mode):
    import webview

    from core.api import Api
    from core.config import DEFAULT_MODEL, esc
    from core.memory import Memory
    from ui.html import HTML

    tmp = tempfile.mkdtemp(prefix=TMP_PREFIX)
    os.environ["MISTAI_DB_PATH"] = os.path.join(tmp, "memory.db")  # before any DB opens
    # Never the user's real facts file: a path in this run's folder, not created.
    os.environ["MISTAI_MY_FACTS_PATH"] = os.path.join(tmp, "my_facts.json")
    os.environ.pop("MISTAI_DEV", None)
    expect_dev = mode == "dev"
    seed = api = None
    result = {"code": 1}
    route_calls = []
    ptt_calls = []

    try:
        seed = Memory()
        for key, value in SEED.items():
            seed.set_profile(key, value)

        Api.check_api_status = lambda self: {"online": True, "reason": "ui_smoke stub"}
        real_flags, real_set_mode = Api.get_ui_flags, Api.set_api_mode

        def get_ui_flags(self):
            if expect_dev:
                return real_flags(self)
            sys.frozen = True                       # this call only (see docstring)
            try:
                return real_flags(self)
            finally:
                del sys.frozen

        def set_api_mode(self, use_backend):
            route_calls.append(use_backend)
            return real_set_mode(self, use_backend)

        Api.get_ui_flags, Api.set_api_mode = get_ui_flags, set_api_mode

        def push_to_talk(self):
            """No mic: replay the real notifications of a press that heard nothing."""
            ptt_calls.append(1)

            def turn():
                self._notify_js('handleListenState("waiting","")')
                time.sleep(0.4)
                self._notify_js('handleListenState("listening","")')
                time.sleep(1.2)
                self._notify_js(f'handleListenState("idle","{esc(Api._PTT_NOTHING)}")')

            threading.Thread(target=turn, daemon=True).start()
            return {"success": True}

        Api.push_to_talk = push_to_talk

        api = Api()
        page = HTML.replace("<head>", "<head>" + _CAPTURE, 1)
        window = webview.create_window("MistAI UI smoke", html=page, js_api=api, hidden=True)
        api._window = window

        def checks(state, saved, ptt, voice, facts, confirm):
            before, listening, note, after = (ptt.get(k) or {} for k in
                                              ("before", "listening", "note", "after"))
            return [
                ("header leaves 'Checking...'", state["online"] not in ("", "Checking..."),
                 state["online"]),
                ("Settings has no model control", state["modelControl"] is False,
                 state["modelControl"]),
                ("page text names no model", state["modelWords"] == [], state["modelWords"]),
                ("old saved model (mistral) ignored: Nova runs, the row is untouched",
                 api.current_model() == DEFAULT_MODEL
                 and api.memory.get_profile("model") == "mistral",
                 [api.current_model(), api.memory.get_profile("model")]),
                ("Gender select shows the saved value (female)", state["gender"] == "female",
                 state["gender"]),
                (f"backend switch {'shown' if expect_dev else 'hidden'}",
                 (state["backendRow"] != "none") == expect_dev, state["backendRow"]),
                (f"Save {'switches' if expect_dev else 'never switches'} the route",
                 saved and route_calls == ([True] if expect_dev else []),
                 {"save finished": saved, "set_api_mode calls": route_calls}),
                ("under-orb button is push-to-talk ('Talk'), old wake button gone",
                 before.get("label") == "Talk" and before.get("oldWakeButton") is False,
                 before),
                ("'Listen for Welcome home' switch and chip are off at startup",
                 before.get("wakeLabel") == "Listen for Welcome home"
                 and before.get("chip") == "Listening: off"
                 and before.get("wakeOn") is False and api.wake_word_active is False,
                 {**before, "python wake_word_active": api.wake_word_active}),
                ("push-to-talk click reaches Python", ptt_calls == [1], ptt_calls),
                ("status shows 'Listening...' with the button highlighted",
                 listening.get("text") == "Listening..." and listening.get("active") is True,
                 listening),
                ("the Talk label reads 'Done' while listening",
                 listening.get("label") == "Done", listening),
                ("the label is back to 'Talk' after the listen",
                 note.get("label") == "Talk" and after.get("label") == "Talk",
                 {"note": note, "after": after}),
                ("'Didn't catch that' shows, then the status returns",
                 note.get("text") == "Didn't catch that" and note.get("active") is False
                 and after.get("text") == "Ready" and after.get("active") is False,
                 {"note": note, "after": after}),
                ("a voice turn shows the heard words (mic), reply and steps",
                 voice == [["msg user voice", VOICE_HEARD, True],
                           ["msg assistant", VOICE_REPLY, False],
                           ["msg memory", "Completed in 2 steps", False]], voice),
                ("'Add facts about me' saves a typed fact and says how many",
                 facts[0] == "Saved 1 fact." and facts[1] == "card-note",
                 facts),
                ("a confirmation shows its question as text with Yes and No",
                 (confirm.get("shown") or {}).get("question") == CONFIRM_Q
                 and (confirm.get("shown") or {}).get("buttons") == ["Yes", "No"], confirm),
                ("clicking Yes answers it once and the buttons go away",
                 list(confirm.get("result") or ()) == ["yes", "button"]
                 and (confirm.get("after") or {}).get("buttons") == []
                 and confirm.get("window") == ["restore", "minimize"], confirm),
                ("no page errors captured", state["errors"] == [], state["errors"]),
            ]

        def poll(js, done):
            deadline = time.monotonic() + WAIT_SECONDS
            while True:
                value = window.evaluate_js(js)
                if done(value) or time.monotonic() > deadline:
                    return value
                time.sleep(0.25)

        def probe():
            try:
                if not window.events.loaded.wait(30):
                    print("FAIL  page never loaded")
                    return
                # Startup has settled once the flags step has applied (the row
                # is shown in dev) and the other cards have loaded.
                def started(s):
                    return (s["online"] != "Checking..."
                            and s["gender"] == "female"
                            and (s["backendRow"] != "none") == expect_dev)
                state = json.loads(poll(_STATE, lambda v: started(json.loads(v))))
                if not expect_dev:
                    time.sleep(1)      # give a wrongly-shown row time to appear
                    state = json.loads(window.evaluate_js(_STATE))
                window.evaluate_js(_PRESS_SAVE)
                saved = bool(poll("window.__saveDone===true", bool))
                # Push-to-talk: click, then follow the states the stub reports.
                ptt = {"before": json.loads(window.evaluate_js(_PTT_STATE))}
                window.evaluate_js("document.getElementById('btn-ptt').click()")
                for key, want in (("listening", "Listening..."),
                                  ("note", "Didn't catch that"), ("after", "Ready")):
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline:
                        snap = json.loads(window.evaluate_js(_PTT_STATE))
                        if snap["text"] == want:
                            ptt[key] = snap
                            break
                        time.sleep(0.1)
                # A voice turn through the REAL Api._voice_ask; only ask_mistai
                # is stubbed (on this instance: no agent, no network).
                api.ask_mistai = lambda message, gender=None, input_mode="text", model=None: {
                    "success": True, "steps": 2, "error": "",
                    "command": {"action": "done", "parameter": "", "speech": VOICE_REPLY}}
                api._voice_ask(VOICE_HEARD, "none")
                time.sleep(0.5)
                voice = [[m["cls"], m["text"], "🎤" in m["marker"]]
                         for m in json.loads(window.evaluate_js(_CHAT))][-3:]
                if window.evaluate_js("window.__x===1"):
                    voice.append("a script in the heard words RAN")
                # Add facts about me, through the real Api.add_my_facts (temp database).
                window.evaluate_js("document.getElementById('btn-add-facts').click();"
                                   "document.getElementById('factsInput').value='I like green tea';"
                                   "document.getElementById('btn-facts-save').click()")
                facts = ["", ""]
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not facts[0]:
                    facts = json.loads(window.evaluate_js(
                        "JSON.stringify([document.getElementById('facts-note').textContent,"
                        "document.getElementById('facts-note').className])"))
                    time.sleep(0.1)
                # A confirmation through the REAL Api.ask_confirmation (typed
                # mode: no speech, no mic). The window stays hidden: restore and
                # minimize are recorded on a stand-in, not done.
                confirm = {"window": []}
                real_window, real_minimize = api._window, api.minimize_window
                api._window = SimpleNamespace(evaluate_js=window.evaluate_js,
                                              restore=lambda: confirm["window"].append("restore"))
                api.minimize_window = lambda: confirm["window"].append("minimize")
                try:
                    asker = threading.Thread(target=lambda: confirm.update(
                        result=api.ask_confirmation(CONFIRM_Q, "text")), daemon=True)
                    asker.start()
                    confirm["shown"] = json.loads(poll(
                        _CONFIRM, lambda v: json.loads(v)["buttons"] == ["Yes", "No"]))
                    window.evaluate_js(
                        "document.querySelector('#chat .confirm .confirm-buttons button').click()")
                    asker.join(5)
                    time.sleep(0.3)
                    confirm["after"] = json.loads(window.evaluate_js(_CONFIRM))
                finally:
                    api._window, api.minimize_window = real_window, real_minimize
                state = json.loads(window.evaluate_js(_STATE))   # errors after all of it
                results = checks(state, saved, ptt, voice, facts, confirm)
                for name, ok, got in results:
                    print(f"{'PASS' if ok else 'FAIL'}  {name}" +
                          ("" if ok else f"  (got {got!r})"))
                result["code"] = 0 if all(ok for _n, ok, _g in results) else 1
            except Exception as e:
                print(f"FAIL  smoke probe crashed: {type(e).__name__}: {e}")
            finally:
                try:
                    window.destroy()
                except Exception:
                    pass

        threading.Thread(target=probe, daemon=True).start()
        try:
            webview.start(gui="edgechromium", private_mode=True)
        except Exception as e:
            print(f"FAIL  WebView2 did not start: {type(e).__name__}: {e}")
    except Exception as e:
        print(f"FAIL  smoke setup crashed: {type(e).__name__}: {e}")
    finally:
        owners = [seed]
        if api is not None:
            owners += [getattr(api, n, None)
                       for n in ("memory", "task_memory", "task_store", "tools")]
        _close_databases(*owners)
        _remove_own_folder(tmp)
    print(f"ui_smoke [{mode}]:", "all checks passed" if result["code"] == 0 else "FAILED")
    return result["code"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--flags", choices=MODES, help="run one mode only")
    args = parser.parse_args()
    code = 1
    try:
        code = main_mode(args.flags) if args.flags else _run_both()
    finally:
        sys.stdout.flush()
        os._exit(code)
