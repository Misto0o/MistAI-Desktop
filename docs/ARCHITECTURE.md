# MistAI architecture

For someone reading the code. The first part explains how the pieces fit;
[Reference](#reference) below has every setting, limit and log line per
subsystem. CLAUDE.md has the rules.

## Processes and threads

One Python process. `assistant.py` builds `core.api.Api` and hands it to
pywebview as the page's `js_api`, so every public `Api` method is callable
from `ui/html.py`'s JavaScript. Python talks back to the page with
`Api._notify_js("handleX(...)")`.

The conversation panel shows one message per task: Python's `_on_step` sends
`handleAgentStep(n, action, "", "", label)` with a friendly step label
(`floating_orb.chat_step_label`, the orb's step names; never the parameter,
and never the `done` step), the page keeps one block per task (live status
line, then a "N steps" chip and the answer from `showResult`), and
questions stay in their own bubble. Subtitles (Settings, default off, needs
the floating orb) are the orb's `subtitle` panel kind: `Api._show_subtitle`,
called only from `speak()` and `speak_narration()`, sends exactly the words
said after the speech level's cut (nothing at Quiet, never a question).

Long work never runs on the UI thread: the agent runs on its own thread
(`AgentLoop.run_project`), the Welcome home listener, push-to-talk and the Talk shortcut have
theirs, a running task's input watch has one (Esc twice, the user's own mouse
and keyboard), the event bus (`core/live_state.py`) has one dispatch thread,
`LiveStateTracker` has its 1 s poll plus a WinEvent hook thread (window
events that let settles end early and an unchanged screen skip a re-read;
screen frames are captured on demand by `WindowWatch`), and the
floating orb has a 4 Hz control thread plus a per-flight animation thread.
`Api._agent_lock` is the run gate: one task at a time; a second typed request
is answered "I'm still working on ..." instead of queued. Talk (Alt+M) during
a task pauses it, and the words stop, continue or correct it. Background jobs
(`JobRunner`), a watched window, the reminder checker and the on-PC speech model's loading have
their own threads and never take that lock.

## A request, end to end

1. **`Api.ask_mistai(message)`** (core/api.py). In this order, without any
   model call: a typed "stop", the Welcome home phrase, "resume <name>", a
   saved routine's exact name or trigger (it runs as a task: run gate,
   planner `plan_from_lines`, every safety gate), fixed filler replies
   ("thanks").
2. **Router** (`core/planner.py` `try_chat`): one small model call
   returns `{"route": "chat"|"task"|"screen"|"research", "reply"}`
   (`"research"` starts a background job, `core/research.py`). Chat replies are
   answered at once. `"screen"` (a question only about what is visible now,
   with no action word in the message: `screen_question_ok`) goes to
   `Api.answer_screen_question`: the window in front's exact text, then ONE
   backend call, or ONE Cohere call on the masked frame when the text is
   thin or the question is visual; nothing at all when that window is a
   never-read app's. While an unfinished task is kept (24 h, `user_profile`
   `unfinished_task`) the prompt names it and may answer `"continue"`,
   which runs that goal with its progress summary. Anything doubtful or
   failed goes to the agent. With no answer after `MISTAI_CHAT_TIMEOUT`
   (default 5 s) a second call runs beside the first for up to 8 s more;
   if neither answers, the wording decides (action-like = the agent, else a
   short "say that again" reply). The log line says why
   (`route=task in 5.90s (retry)`). The router and
   the agent get the same context block (`AgentLoop._recent_conversation_block`:
   recent turns plus the last answer's items from the in-memory
   `LastResult`, within the old size cap).
3. **Run gate, minimize, plan.** `PlanRunner` (`core/planner.py`) runs
   simple goals (short commands, questions, "go to X and read Y") as one
   phase with no planning call; other goals get one planning call that
   returns a small DAG of phases. A failed phase blocks only the phases
   that depend on it; progress is saved in `core/memory.py`.
4. **`AgentLoop._loop`** (`core/agent.py`) runs one phase, at most 15
   steps. Each step:
   - screen context: by default only the window title and the Open apps
     list on the first read (`MISTAI_LAZY_VISION=2`), the window's own
     accessibility text when it is enough (`MISTAI_UIA_FIRST`), vision only
     when needed, and re-read only after something changed
     (`MISTAI_VISION_GATING`);
   - one model call with the system prompt (`_build_system`) and the
     history; the reply is one action, or 2-4 predictable input steps
     (`"steps"`, `MISTAI_BATCH_STEPS`) that then run without further model
     calls;
   - guards, in order: valid action name, project-workspace rules, repeated
     failures, repeated identical input, repeated success, a declined
     action, the user stepping in, then the confirmation gate
     (`core/authority.py`);
   - `Executor.run`, then an observation appended to the history (result
     text cut to the tool's `result_chars`, notes for unsubmitted typing,
     credentials, instruction-like text, contradictions).
   - A `done` is checked once: if its answer states numbers the last read
     doesn't show, follows unsubmitted typing, has no answer to a question,
     or input went astray, the model gets one reminder.
5. **`Executor.run`** (`core/executor.py`): reroutes UIA actions to OCR in
   browsers, asks the destructive guard (`core/guard.py`), calls `Api._exec_sync`, waits the tool's settle time, runs the
   ground-truth verifier, scores confidence, falls back to the tool's
   `fallback_tools` when confidence is low, and writes the audit line
   (`core/audit.py`).
6. **`Api._exec_sync`** dispatches to an `_act_*` handler, which reports its
   detail in `api.last_result_text`.

## Where the code lives

| area | files |
|---|---|
| UI pages (main, floating orb, panels) | `ui/html.py` |
| glue, handlers, voice, settings | `core/api.py` (`Api` plus its browser, system, window, Welcome home and initiative (routines, briefing, `notify_user`) mixin classes) |
| router / planner | `core/planner.py` (conversation router, planner, `PlanRunner`) |
| loop / execution / verification | `core/agent.py`, `core/executor.py` (`Executor` and the verifiers) |
| tool metadata and rules | `core/tools.py` (`SPECS`, `requires_confirmation`, `REASON_POLICY`, the command allowlist, file-write targets) |
| confirmations and safety | `core/authority.py` (the one gate decision), `core/guard.py` (destructive guard), `core/audit.py` (local audit trail) |
| screen | `core/screen.py` (frame buffer, Cohere vision, accessibility text), `core/click_handler.py` (OCR/UIA/vision clicks, UIA navigator) |
| browser | `core/browser_session.py` (Playwright Firefox, own profile, headless one for jobs), `core/browser_signins.py`, `core/video_resolve.py` |
| background research | `core/research.py` (on the job runner) |
| app launching | `core/start_apps.py` (the Start menu's app list) |
| live state and events | `core/live_state.py` (event bus, clipboard owner, live state, watchers, Talk shortcut, job runner, task pause and input watch) |
| storage | `core/memory.py` (Memory incl. routines, TaskMemory, TaskStore), `core/tools.py` stats (SQLite in `~/MistAI/memory.db`, or `MISTAI_DB_PATH`) |
| settings and pure helpers | `core/config.py` (also the backend URL/key choice) |
| voice | `core/stt.py` (on-PC speech recognition, push-to-talk recorder), `core/tts.py` (speech, voice-turn timing, wake recalibration) |
| console logs | `core/run_log.py` |
| files and projects | `core/workspace.py` (workspace state, `find_file` search) |
| overlays | `core/caption.py` (shared Tk root, splash, click indicator) |
| floating orb and panels | `core/floating_orb.py` (window, geometry, spring motion, panels), `core/orb_behavior.py` (pure rules) |
| Welcome home | `core/greeting.py` (pure: settings, phrase matching, work notes, the open list's validation, the recap and briefing text, the clap detector, the trigger gate); `core/api.py` `WelcomeHomeActionsMixin` (the routine and its openers) |

Welcome home is a fixed routine, never an agent task: the trigger passes one
gate (`_welcome_gate`), then `run_welcome_home` speaks the response, opens
the user's open list in order through existing openers only (VS Code's
verified launch path, the open_app resolver for a known app name, File
Explorer for an existing folder, `open_url` for an http(s) address; no shell
strings, no model call) and shows the recap (`greeting.welcome_recap`: work
notes, reminders and the unfinished task as chosen, plus one line per item
that failed). Git is read only when the recap shows work notes.

Each merged file starts with a section index; every section has a banner
(`# ====` / TITLE / `# ====`), so Ctrl+F on a title lands in one place.

The `Api` mixin classes group handlers by topic and `Api` inherits them.
They never read a module-level name tests patch on `core.api`
(`wake_clips_enabled`, `recipient_match`, `_show_window_async`,
`HEARTBEAT_SECONDS`); `tests/test_api.py` (API STRUCTURE section) pins that.

## Adding an action

Three places: a `ToolSpec` in `core/tools.py` `SPECS` (settle time,
confidence, destructive/confirmation flags, fallbacks, verifier,
`result_chars`) plus its `_PLAYBOOK` entry (one-line purpose, exact parameter
format, limits, example), from which the prompt's action menu is generated;
a dispatch line in `Api._exec_sync`; optionally a verifier in
`core/executor.py`. The model sees one line per action and can call
`describe_action` for the full entry. `tests/test_agent.py` (ACTION PLAYBOOK section) keeps
the registry, the dispatch and the menu in sync.

## Safety gates

In the loop, before `Executor.run`, `authority.decide` makes the one decision:
`ToolRegistry.requires_confirmation` (destructive specs, commands off the
read-only allowlist, overwriting or unusual file targets, dangerous click
text, raw-coordinate clicks, Enter unless `Api.enter_target_is_safe()`) and
secrets in outgoing text; `Api.ask_confirmation` asks with Yes/No buttons;
unclear twice = the phase ends. `quick_message` has its own setting
("Ask before sending": always / when unsure; an old saved "never" still
works) and checks the recipient on screen before typing and again right
before Enter. Then `core/guard.py` looks at the real window inside
`Executor.run`. Input
handlers refuse to type when the intended app is not in front. Batched
steps go through every one of these gates individually.

**Never-read apps** (`core/config.py` NEVER-READ APPS): one list (Settings,
`user_profile` `never_read_apps`) and one check, `never_read(hwnd)` (cached
2 s, exact process matching, fail closed). Every read path asks it: captures
black out the windows' rects (`mask_never_read`, in `screen.capture_screen`,
`WindowWatch._capture`, `CohereVision._call`, the OCR frame and the
screenshot action), UIA text, control lists, click probes and type
read-back return nothing, and titles become the app's label (LiveState
snapshot, prompt, workspace, results, audit). The agent sees `NOT READ: ...`
as a result string; the destructive guard still reads dialog names locally
and redacts its question, observation and audit line.

**Never-read websites** (`core/config.py` NEVER-READ WEBSITES): a second list
(`user_profile` `never_read_sites`, hosts; a pasted URL is normalized to its
host) checked by domain only (exact host or a subdomain, never a substring
or a title) against the exact address of MistAI's Playwright page.
`BrowserSession` publishes that address (`config.set_browser_page`) after
every action, on every main-frame navigation (redirects) and once a second
while idle; while it matches, MistAI's browser windows count as never-read
in `never_read(hwnd)`, so every window path above covers them, labelled
`[never-read site: <host>]`. The browser's own reads (`get_text`,
`page_text`, `main_text`, `elements_text`, page problems, media, signed-in
check, link boxes, click, fill) check the page address again on the worker
before and after reading. Navigation, tabs, back, scroll, keys and close
still work; the result says `NOT READ: this site is on your never-read
list...`. `redact_sites` turns such addresses into the label in the
workspace block, the conversation block, the context store and the audit.
The user's own browsers are not checked by address.

## Tests and harnesses

- `python -m pytest -q`: unit and integration tests; Windows calls, sleeps,
  threads and the backend are faked. UI pages are executed in Node against a
  fake DOM where Node is installed.
- `tools/run_scenarios.py`: scripted scenarios through the real
  `Api.ask_mistai`; `--stub` scripts the model and blocks the network;
  `--compare` runs each in three vision modes. Backend/network failures are
  reported as INFRA.
- `tools/live_checks.py`: safety and behaviour checks (`--stub` by default;
  `--live` on a real desktop).

# Reference

One part per subsystem, for changing that subsystem: settings, limits, log
lines, measured numbers and the tests that pin them. The rules themselves are
in [CLAUDE.md](../CLAUDE.md).

## Settings, logs and environment flags

- `tests/conftest.py` puts the repo root on `sys.path`. Tests monkeypatch `time.sleep`,
  `threading.Thread`, and similar, so no real desktop or network is used. It also stubs
  `Api.launch_window_check` (a real window switch) and `Api._welcome_after` (a real timer) for
  every test; the real methods are `conftest.API_ORIGINALS[name]`.
- Tests are 12 files by area (orb, voice, confirmations, privacy, agent, screen, browser, windows,
  planner, memory, harness, api), each with a SECTION INDEX; a section is one former test file.
  Clashing helpers carry a section prefix (`_wake_word_audio`); sections with an autouse fixture
  (or a clashing test name) are classes (`tests/test_orb.py::TestOrbMotion::test_x`). Put new
  tests in the section of their area.
- Native crashes: `config.enable_crash_log()` (first line of `assistant.py` `main()`, and
  `tools/run_scenarios.py`'s `__main__` block only, never `main()`, which tests call) points
  faulthandler for every thread at `crash.log` in Mist's data folder (`crash_log_dir()` = the
  folder of `memory_db_path()`, normally `~/MistAI/`) (append, one handle kept open; frames only;
  works frozen; never raises; faulthandler has one target, so this replaces its stderr output).
  Capped: past `CRASH_LOG_MAX_BYTES` (200 KB) at start it becomes `crash.1.log` and a fresh file
  starts.
- Run log (`core/run_log.py`, installed by `main()` right after `enable_crash_log()`):
  stdout/stderr are tee'd as-is, whole lines only (each thread's partial line is held until its
  newline, 8 KB or a flush, then written under one lock for both streams, so threads never
  interleave; the streams are wrapped even with the run log off) (what the console shows; stderr
  only what `FilteredStderr.shows`) to `~/MistAI/logs/run_<YYYYMMDD_HHMMSS>.log` and a plain copy
  `last_run.log`, plus a header (time, version, Python, frozen, pid, verbose flag, `HEADER_FLAGS`
  set: names and short token values only, never keys or paths) and an end line (`normal exit` |
  `uncaught exception` | `run log turned off in Settings`). Buffered; flushed every 2 s, past 64
  KB, after uncaught exceptions (main and thread excepthooks) and at exit; a native crash loses at
  most ~2 s (its stack is in crash.log). One run stops at 5 MB (one line says so). Rotation
  deletes only exact `run_*.log` names in that folder: 10 runs kept, old ones + 5 MB within 20 MB.
  A failure prints one `[RunLog] ...` line, never breaks the console. On: Settings > Run logs
  "Save run logs" (`user_profile` `run_log`, default on, read read-only from the database at
  start; `Api.get/set_run_log_setting`, `open_logs_folder`), `MISTAI_RUN_LOG=0|1` overrides.
- `MISTAI_DB_PATH` overrides the SQLite path for memory, tool stats, task store, and task memory
  (used by the harness so it never touches the real database).
- Logs are content-free unless `MISTAI_VERBOSE_LOGS=1` (`config.verbose_logs()`, read at call
  time): thinking, heard words, typed text, task text, plan names, click queries, OCR/UIA/vision
  words, window titles, paths and failure details print as lengths, exception types or fixed
  labels; any new console text needs the flag too (`tests/test_privacy.py` (PRIVACY CANARIES
  section) pins it). The flag is ignored in built apps (`sys.frozen`). Skim logs before sharing
  either way.
- Other settings (env, read at call time): `MISTAI_VOICE_DIAG=1` numbers-only `[VoiceDiag]` line
  per listen; `MISTAI_CONFIRM_LISTEN` = `shared` (default) | `ptt` | `lead` set-up of
  confirmation/ask_user listens (A/B); `MISTAI_CONFIRM_REMINIMIZE` (default on) re-minimizes
  MistAI after a confirmation; `MISTAI_SKIP_VERIFIED_READ` (default on) makes the read after a
  verified `open_app`/`switch_app` title + Open apps only (once per phase); a verified launch
  whose app is not in front gets one `Api.launch_window_check` (one `switch_to_app`, then the
  window by process + title: `raised` | `behind`, which adds one `LAUNCH CHECK:` line to that
  read's screen context, | `no window` = vision as before), logged `[Screen] launch check: <label>
  -> title check, no vision|vision read`; `MISTAI_VISION_Y_NUDGE` (default 30) px added to vision
  clicks with y < 80; `MISTAI_TASK_ACK` (default on) spoken "On it." for voice tasks;
  `MISTAI_NARRATION` = `milestones` (default) | `off` (the heartbeat); both also follow How much
  Mist speaks (Settings); `MISTAI_HISTORY_HOURS` (default 24, min 1) conversation retention;
  `MISTAI_CHAT_TIMEOUT` (default 5, 1-30) seconds before the router asks a second time (at most
  `config.CHAT_RETRY_TIMEOUT` 8 s more, see Request flow); `MISTAI_SINGLE_SHOT` (default on since
  2026-12-06, `0` = off) the router also answers `"single"`, and only an explicit `true` for that
  same message skips the planning call (logged `[Conversation] single deliverable: yes|no`; skips
  log `[Planner] skipped (simple goal|router: one deliverable|continue)`); `MISTAI_INPUT_PAUSE`
  (default on; off when unattended) pauses a task before a step that needs the mouse, keyboard or
  Mist's browser while the user uses it (see The user steps in); `MISTAI_ROUTER_VIA_AGENT` (default on since 2026-12-26, `0` = the plain
  message form, which took a median 3.6 s against 1.9 s for agent steps in real logs) sends
  router, planner and other small calls in the agent request form (`"mode": "agent"`, `system`,
  `messages`; the router's system prompt is one voice line, `planner.ROUTER_SYSTEM`) with the same
  prompts and schemas, failing closed as before; `MISTAI_UIA_FIRST` (default on) and
  `MISTAI_BATCH_STEPS` (default on), see Agent behavior; `MISTAI_WINDOW_EVENTS` (default on; tests
  and rollback only) the WinEvent hook below; `MISTAI_SEARCH_ENGINE` = `duckduckgo` (default:
  browser_search tries DuckDuckGo's normal page, then its HTML endpoint on a block or empty page,
  then fails with "the search was blocked"; no other engine, no escalation) | `google` (Google,
  then DuckDuckGo HTML); `MISTAI_BROWSER_SEED_PROFILE` (1/0) overrides Settings > Browser sign-ins
  "Let Mist use sign-ins from my browser" (see Browser); `MISTAI_BROWSER_PRESTART` (1/0) overrides
  "Start Mist's browser early" (see Browser). Developer-only orb overrides (1/0, win over the
  Floating orb switch): `MISTAI_ORB_FLIGHT`, `MISTAI_ORB_POINTER`, `MISTAI_ORB_IDLE_DRIFT`;
  `MISTAI_PANEL_ANCHOR` pins the task panels to one anchor (see Entry and UI).

## Subsystems

### The user steps in

`core/live_state.py` TASK PAUSE and USER INPUT WATCH; `core/api.py` THE USER STEPS IN; tests:
`tests/test_windows.py`, `test_voice.py` TALKING TO A RUNNING TASK, `test_agent.py` THE USER STEPS
IN, `test_confirmations.py` (quick_message). Only while a task runs, `InputWatch` holds two
Windows low-level hooks (keyboard, mouse) on its own thread. Input a program sent carries Windows'
injected flag and is ignored, so Mist's own clicks and typing never count; pointer moves are also
ignored while an action runs (`SetCursorPos` jumps never reach the hook; checked 2026-12-26). A key
is only compared with Esc, the modifiers, volume keys and the
Talk shortcut; nothing is kept or logged. The hooks can't see input to windows running as
administrator.

- *Esc twice* within `ESC_GAP_S` 0.6 s stops the task, in any app (a single Esc still reaches the
  app and does not pause).
- *The user's mouse or keyboard* (a click, the wheel, a key, or 60 px of movement within a second)
  is noted and pauses the task only before a step that needs it (`tools.step_input` "input": real
  mouse or keyboard input, and steps that put another window in front, such as `open_app`,
  `switch_app`, `open_url` and a `run_command` that opens something or sends keys). Steps in Mist's
  own browser and background steps (files, commands, reads) go on. A new action counts as "input"
  until it is listed in `tools._BACKGROUND_ACTIONS`. The note stays until the user answers, so a
  desktop step that comes much later still asks first.
- *Mist's browser*: a click, the wheel or a key in its window (by the process path, looked up once
  per process), after the task first used it, pauses the task before its next `browser_*` step.
  Moving the pointer over it does not.
- Input counts only after the task's first action, not within `INPUT_GRACE_S` 1.5 s of an answer,
  not on Mist's own windows, and not while Mist waits for an answer. The pause comes before the
  step's confirmation question. The chat and the voice say how to go on.
- While input is noted, the automatic screen context is title + Open apps only: the window in front
  is the user's, not the task's.
- *Talk* (Alt+M, the button, the orb) during a task pauses every step and listens once. Refused only while
  a question is open or the task is stopping.
- What the user says or types then (`Api._steer`): a stop word stops; "continue" goes on; anything
  else is a correction. The model gets it as the user's words, later phases get it too
  (`PlanRunner._frame`), and it never answers a confirmation. Nothing heard = the task goes on.
- After a pause the pending action, the rest of a batch and a yes given for that action are
  dropped, and the screen is read again. An app or window step that already worked may run once more
  (the repeat guard used to refuse the switch back to the app). `quick_message` checks between its own steps and does not
  send. An input pause ends by itself after `PAUSE_LIMIT_S` 600 s: the task ends as unfinished.
- Logs labels and word counts only: `[Control] ...`.

### Entry and UI

`assistant.py` creates `core.api.Api` and passes it to pywebview as `js_api`. The UI is one HTML
string in `ui/html.py` that calls `Api` methods from JS. The orb shows one state (`orbState`:
push-to-talk listening > speaking, from `is_agent_busy().speaking` > thinking, a running task >
idle) as `data-state` on `#orb-wrap`, in the same look as the floating orb (ui/html.py `orb_css()`
+ `orb_layers()`, built from `config.ORB_TINT`, sized by `--s`; one look per state for all ten;
every layer inside the disc, no outer rings or glows; static under `prefers-reduced-motion`). Idle
motion is compositor-only (the idle breath is the opacity of a white film, `.disc::after`, never a
`filter` animation, which repainted every frame); both orb pages paused animations when
hidden/minimized (`data-hidden`, from `visibilitychange`) and the floating orb's poll slows to
`HIDDEN_POLL_MS` 2000 ms then. Audio-reactive core (`.heart`): while listening or speaking,
`--lvl` (0..1, smoothed by the shared `orbLevel` JS on animation frames, fast attack, slow decay;
transform/opacity only) scales and brightens it; `data-level="none"` (no level: the pyttsx3 voice)
breathes instead. The levels: `Api.audio_level()` = `{"mic", "tts"}`; mic = the open listen's
`_StoppableStream` chunk RMS as dBFS mapped -50..-15 to 0..1 (`mic_level`; push-to-talk and
stop-event listens only, never the wake loop; 0 when the listen ends); tts = `NeuralTTS.level()`,
a 50 Hz RMS envelope of the decoded edge-tts audio (computed after `sd.play` starts) at the time
since play, 0.0 when nothing plays, None for pyttsx3. The main page polls `audio_level` every 80
ms only while listening/speaking. Its speaking look follows `is_agent_busy().speaking`: the 1.5 s
`syncBusy` interval is the idle baseline, and a 250 ms check (`kickFastSync`/`wantFastSync`) runs
only while a task, speech or a push-to-talk turn is active, or for 20 s after a send or a listen
ending (a chat reply starts speaking then), and stops by itself. Never push state with
`evaluate_js` (it blocks the caller until the shared WinForms UI thread runs the script).
Python-to-page calls go through `Api._notify_js`: one ordered sender thread (`PageUpdates`, a
`threading.Thread` captured at import, so tests' inline-thread patches never touch it); the caller
waits at most `NOTIFY_WAIT_S` 0.25 s, then goes on; logs only the page function's name
(`js_label`): `[UI] page update took X.XXs (<fn>)` (over 0.5 s), `[UI] page busy: not waiting for
<fn> (over 0.25s)` (at most every 10 s). A push-to-talk turn's `[VoiceTiming] ptt:` starts at the
press and marks each handoff: turn_thread, page_waiting, mic_acquired, mic_open, listen_start,
speech_end, stt_done, page_idle, profile_read, turn_shown, router_start (ask_mistai, voice mode),
router_done, first_step (measured 2026-12-07: a press from Alt+M right after the Settings shortcut
capture waited ~9.3 s between stt_done and the router call, on the two page updates). Settings >
Floating orb (off by default, `user_profile` `floating_orb`) opens `core/floating_orb.py`: a small
frameless always-on-top window (`ORB_HTML`, a flat frosted disc tinted by `config.ORB_TINT`;
js_api `OrbBridge`: `orb_state()`, `grab(on)` (a user drag, Stage 2) and
`talk("start"|"stop"|"toggle")`, which maps a hold (start on 280 ms still, send on release), a tap
(toggle) and a drag (> 6 px, never talk) onto `Api.push_to_talk`) that stays visible while the
main window is minimized. Once shown it is placed in physical px inside the primary monitor's work
area (`place()`: the big size x scale, 16 px x scale from the right and bottom) and cut round with
ctypes `gdi32.CreateEllipticRgn` + `SetWindowRgn` (pywin32 has no `CreateEllipticRgn`); it logs
`[FloatingOrb] at x,y size w,h monitor-scale s` and failed calls by name and error code. It is
excluded from capture (`WDA_EXCLUDEFROMCAPTURE`, black box before Windows 10 2004), masked from
OCR by handle (`extra_own_windows_fn`), never activates (`WS_EX_NOACTIVATE`, verified on show,
plus a `WM_MOUSEACTIVATE` -> `MA_NOACTIVATE` subclass), has no title (title lookups skip it),
lives in MistAI's PID (Open apps skips it), and input is refused while it is in front. A 4 Hz
control thread (`FloatingOrb.tick`) resizes it about its center with a cancellable `Tween`
(SetWindowPos + a new circle per frame): big idle/listening, medium thinking/speaking, small
docked: `config.orb_sizes()`, `MISTAI_ORB_SIZES="big,med,small"` read at call time (default
82,70,28; bad input = default), logical px x monitor scale; dragging it at home moves home.
Windows are created with `min_size=(1, 1)` (pywebview's default (200, 100) clamps every resize),
the actual rect is read back and logged (`requested W,H actual W,H`) and the region cut from it;
the orb's window and page background is the disc's rim colour (`config.orb_background()`).
`hide_from_taskbar` sets WS_EX_TOOLWINDOW|NOACTIVATE, clears APPWINDOW and hides + re-shows the
window (the taskbar only re-reads styles on show). Moves are a retargetable damped spring
(`core/floating_orb.py`, closed form, position from `perf_counter` only; `MISTAI_ORB_MOTION` =
lively (default, small capped overshoot, a lean-back before long flights) | calm (critically
damped)), paced per refresh by `FramePacer` (DwmFlush, else a high-resolution waitable timer, else
timeBeginPeriod + sleep) on an above-normal thread with a 1 ms switch interval; one
`SetWindowPos(SWP_FRAME)` per frame (ASYNCWINDOWPOS, no logging or locks); size changes are short
timed steps and the region is recut only then; `orb_layout.flight_plan` resizes before take-off or
after landing, never mid-flight; a goal that moves in flight retargets (`Tween.retarget`); a
dock's dwell starts at the landing; Windows animation effects off (SPI_GETCLIENTAREAANIMATION) =
jump. `MISTAI_ORB_FRAME_STATS=1` (ignored when frozen) logs one numbers-only `frame stats` line
per flight. `MISTAI_ORB_DEBUG_CAPTURE=1` (ignored when frozen) leaves the orb and panels
capturable. Following the task (`orb_option("orb_flight")`: on with the one sidebar switch
"Floating orb", which also turns on the pointer and idle drift (config FLOATING ORB SWITCH);
`MISTAI_ORB_FLIGHT` overrides; the old "Orb follows the task" / "Orb points before clicking" /
"Idle drift" switches were removed and their saved rows `orb_flight` / `orb_pointer` /
`orb_idle_drift` are ignored, left in the database; `set_orb_option` refuses them): after the
task's first action the target is the window in front (re-checked right after each step and every
0.1 s for 2 s after it; browser_* steps use MistAI's Playwright Firefox window; never MistAI's own
windows, the orb, panels, the taskbar/shell or Task Manager; the window that was in front before
the task only if it is the app the step opened or switched to) and the orb flies an upward arc to
`orb_layout.dock_position` (right of the target, then left, above, below; never over it when a
side fits; inside that monitor's work area) and goes small; a target covering 90%+ of its work
area docks inside it with `dock_inside`, beside the element the step's click touched
(`last_element_rect` on the click handler / UIA navigator) or at the middle of the nearest inner
edge (never a corner); a docked arrival dwells 1.5 s (`DWELL_S`) unless stopped; after a
successful browser_search it tours up to 4 result links (`BrowserSession.link_boxes` via
`page.evaluate`: up to 12 de-duplicated candidates with hidden/ad flags, numbers only;
`orb_layout.classify_page_rects` keeps the first 4 visible non-ad ones centred in the viewport,
logs `tour candidates found/measured/accepted/rejected` with reason labels, re-reads once after
0.4 s if fewer than 4 were found; any accepted rect outside the browser window = no tour), 0.7 s
each in the page margin, choreography only (no steps or events), cancelled by the next
`AgentStep`; on the final answer it flies medium to the left of the answer panel while
`tts.speaking` (else a capped word-count estimate), then home; with no target it stays where it
is; the chosen target is logged as numbers and a reason label (the task's first target and the
first change after each step at once, other changes only after holding `TARGET_LOG_STABLE_S` 0.5
s, with `(N short changes skipped)`); it is click-through (`WS_EX_LAYERED|WS_EX_TRANSPARENT`)
while the agent runs, then speaks medium and flies home big. Settings "Task panels" (`orb_panels`,
or `MISTAI_ORB_PANELS`; default off; needs the orb shown): `core/floating_orb.py` opens three
windows hardened like the orb and listed in its `handles()` (so OCR masking and the input refusal
cover them): a steps list (`label_for`: a label from the tool's categories, e.g. Clicking, Typing,
Reading the screen, Running a command; ticked from `ActionExecuted`/`ActionFailed`) and the
answer, fed by the bus event `AgentStep` (`AgentLoop._publish_step`, never logged), placed
automatically on the target's monitor (else the primary): once per task, at the first panel,
`orb_behavior.choose_panel_anchor` takes the five anchors (top-right | top-left | top-center |
bottom-right | bottom-left; `orb_behavior.panel_stack` for steps + answer, 16 px inset, 12 px gap,
unclamped), drops any outside the work area or overlapping the orb, the click target (`point`) or
the task's window, and picks one at random (`OrbPanels(rng=)`, injectable; never the previous
task's anchor when another is clear); none clear = the least-overlapping one (orb/click target
first, then the window, then off-screen area; ties random, no repeat); logs `[OrbPanels] anchor
<a> (random|only|fallback|override)`; `MISTAI_PANEL_ANCHOR` pins it (developer only). The stack
stays there for the task (the orb now docks and points clear of the shown panels,
`OrbPanels.obstacle_rects`) except that it moves to another anchor while it would cover the click
target being pointed at; the old preset dropdown (`panel_anchor`) and saved positions
(`panel_positions`) are no longer read (rows left in the database), sliding in from above, each
with a close (`PanelBridge`: `panel_state`, `dismiss`), closing `ANSWER_S` (8 s) after the
answer's speech ends and at once on TaskFailed/TaskPaused, a stop, or `AgentStep` "failed" (agent
call failed / network sentence), when the orb also goes home. `MISTAI_PANEL_BLUR` (default off)
tries the Windows 11 DWM backdrop; the log says `panel style: blur|plain` once (plain = a rounded
region). Pure geometry, tested heavily: the ORB LAYOUT GEOMETRY sections of
`core/floating_orb.py`. **Stage 2 behavior** (pure rules in `core/orb_behavior.py`: no Win32,
threads or logging; `floating_orb.py` only applies them; tests: `tests/test_orb.py` ORB BEHAVIOR
sections). *Pointer* (`orb_pointer`: on with the Floating orb switch, `MISTAI_ORB_POINTER`
overrides; acts only with the orb shown and flight on): every click path calls
`Api._orb_point(rect or point)` right BEFORE sending the click (`click_handler.call_pointer` in
`_execute_click` (OCR, vision, nth), `activate_element`/`click_element` (uia_click by name or
number, once), `_act_click_coords`, and `BrowserSession._point_orb` for browser_click: the
element's viewport rect mapped like the search tour, `pointer_active_fn` checked first so nothing
is evaluated when off); `FloatingOrb.point_at` publishes `events.ORB_POINT` {rect, seq}, the
control thread flies small beside the target (`pointer_spot`: right > left > below > above, gap
10, the click point always `POINT_MARGIN` outside the orb, clamped to the target monitor's work
area, user-placed panels avoided, else the farthest corner, else no point) with the `point` spring
(damping 0.9, `POINT_SETTLE_S` 0.4: within 12 px in ~0.2 s, overshoot < 3 px) after a 0.05 s
shrink (`pointer_plan`), and the click waits until it is within `POINT_ARRIVE_PX` 12 px of its
spot, at most `POINT_WAIT_S` 0.35 s (`capped_wait`); then it pulses once (the inner `.ring`,
`data-pulse`; the bridge's `pulse` counter + `fast` poll for 2 s) and holds `POINT_HOLD_S` 1.5 s
(dock `pointer`, not retargeted in flight). Skipped at once with no event and no wait when the orb
is hidden, flight is off or the pointer is off (`pointer_skip_reason`). While the pointer is
active the old ring marker (`ClickIndicator`) is not drawn; otherwise it stays, after the click,
as before. Logs `[FloatingOrb] point landed|capped after X.XXs`, `point <side> size N`, `point
skipped (no-room)`. Measured with a scratch bench (real Tween/spring/control loop, fake Win32, no
window): 149 ms median / 242 ms max added per click. *User drag*: the orb page calls
`OrbBridge.grab(true)` on pointerdown and `grab(false)` on pointerup/cancel/blur (the bridge is
now orb_state, talk, grab); a grab cancels the Tween, the tour and the drift and the tick does
nothing until the release (or `GRAB_MAX_S` 30 s); the release adopts the dragged rect as home when
no task runs (`_adopt_drag(user=True)`, also from a drift spot). While a task runs the orb is
click-through, so there is no grab then. *Idle drift* (`orb_idle_drift`: on with the Floating orb
switch, `MISTAI_ORB_IDLE_DRIFT` overrides): `DriftPlanner`: after a random 20-60 s of allowed idle
(state idle, no task, no panel shown, not fullscreen, not grabbed, Windows animations on, at home)
it flies 40-100 logical px (`drift_target`, inside the work area, so never over the taskbar) with
the calm spring, rests 3-6 s and flies home calm; a task, a cursor within `HOVER_PX` 150 of the
orb (read with GetCursorPos only when a drift is due and while away), a panel, fullscreen or
animations off ends it at once (a grab stops it in place). No frames run while resting (`state()`
stays idle: dock `drift` is not docked). Quiet-down: a drift due `QUIET_AFTER_S` (600 s) after the
last user activity (a task, any non-idle state such as push-to-talk or speech, a grab, the cursor
near the orb, a typed message via `Api._orb_activity`) goes quiet instead: no drifts until the
next activity (the cursor is then read at most once a second); fullscreen, panels, the setting and
animations are not activity. Drift lines carry HH:MM:SS: `drift out (waited Xs of delay Ys; idle
Ns)`, `drift home`, `drift quiet: idle Ns`, `drift resumed (<label>)`. *Fullscreen*
(`FullscreenWatch`, polled from the tick at most every `FS_POLL_S` 1 s, changes after 2 agreeing
readings): fullscreen = the foreground window (not ours, not the shell/Task Manager) covers its
whole monitor rect (taskbar strip included; a maximized window does not) or
`SHQueryUserNotificationState` is QUNS_BUSY / RUNNING_D3D_FULL_SCREEN / PRESENTATION_MODE.
Decision (`fullscreen_action`): fullscreen and no task = the orb window is HIDDEN (`ShowWindow`
SW_HIDE; the panels too; not dimmed), shown again with SW_SHOWNOACTIVATE when it ends or a task
starts; during a task it stays visible and does not drift. Logs `fullscreen app in front: orb
hidden` / `orb shown again (task|fullscreen ended)`. *Movable panels*: each panel page has a top
strip with pywebview's `pywebview-drag-region` (works with easy_drag off); `OrbPanels` notices a
window that moved away from where it last put it (ignoring `OWN_MOVE_S` 0.5 s after its own posted
move), leaves it alone while it moves, and once still for `DRAG_SETTLE_S` 0.6 s keeps it where it
was dropped for the rest of this task only (`OrbPanels._dragged`, cleared when the next task
starts; never saved). Shown panels are obstacles for the orb's docking (`dock_clear_of`) and
pointer. Panels stay capture-excluded, no-activate and in `handles()`. **Multi-monitor / mixed DPI
is UNVERIFIED**: everything is physical px from the existing helpers and clamped to
`monitor_for_rect` of the target, but none of stage 2 has been run on a mixed-DPI multi-monitor
setup (the panels use the current target's work area, not to the monitor they were dropped on).
Floating orb states (`orb_state(api, signals, docked)`, first match wins): listening > waiting >
speaking > error (6 s) / completed (2.5 s, both from the end of speech) > reading > planning >
executing (an action running, or docked) > thinking > idle; big for idle/listening, small docked
(medium there for waiting/reading), else medium. They come from content-free bus signals
(`events.ORB_SIGNAL`, never logged, published only while the orb is shown): `started`/`finished`
(outcome + reason label) in `PlanRunner.run_goal`/`resume` for every task, one-node ones too
(which still emit no Task* events); `planning` around make_plan's `_llm`; `reading` around
UIA/vision screen context and `analyze_screen`/`read_screen_text`; `waiting` in `ask_confirmation`
and ask_user (question text only with Task panels on). All looks are the shared CSS in `ORB_HTML`
(`data-state`; `data-motion="still"` when Windows animation effects are off, like reduced motion).
The page polls `orb_state()` every 500 ms (`ORB_POLL_MS`), every 80 ms (`ORB_FAST_POLL_MS`) while
listening or speaking, when the reply also carries `level` (`state_level`: the mic, or the voice,
None for pyttsx3); each poll schedules the next (setTimeout, never stacked). Panels add
display-only `waiting` (question + hint) and `error` (`ERROR_REASONS` sentence) kinds
(`STATUS_KINDS`, no buttons; `dismiss` refuses them). `Api` (`core/api.py`, very large) wires
every subsystem together: the Welcome home listening loop (on-PC speech, or Google when selected),
TTS, and the `_act_*` action handlers; topic groups are mixin classes in the same file that it
inherits (browser, system, window handlers). The mixin classes never read a name tests rebind on
`core.api` (`wake_clips_enabled`, `recipient_match`, `_show_window_async`, `HEARTBEAT_SECONDS`);
such methods stay on `Api` itself (`tests/test_api.py` (API STRUCTURE section)). Merged modules
(api, floating_orb, config, planner, live_state, memory, screen, click_handler, caption, tts,
workspace, executor) start with a SECTION INDEX; each section has a `# ====` / TITLE / `# ====`
banner. A module reached through a module object keeps its old local name by an aliased import
(`from . import live_state as clip`), and planner/executor/live_state import themselves that way.

### Settings

No switches in the sidebar. The header's `#listen-chip` ("Listening: off|on") toggles listening
like its switch. The gear opens one full-window modal (`#apiModal`, `ui/html.py`
`.settings-modal`): dim backdrop, title "Settings", X and Esc close (focus moves into the search
box on open, is trapped while open, and returns to the gear), changes save live (the API key has
its own "Save key"), a search box (`filterSettings`: rows' `data-label` + name, across categories,
a no-match line) and a left rail of seven categories (`cat-*` tabs, arrows/Home/End; `pane-*`
sections): General (how Mist addresses you, Floating orb, Task panels and Subtitles (both dim
while the orb is off), Messages, About me), Assistant (Routines list with Delete / Delete all,
upcoming Reminders with Cancel, `sw-briefing` "Briefing at first launch", the kept unfinished
task's age + Forget), Voice & Listening (Listening: "Listen for Welcome home" `sw-wake` with its
disclosure, "Listen at launch"; Claps; Speech; Talk shortcut), Welcome Home (on/off, phrase,
response, open list + recap, Recap shows, details), Browser (sign-ins, prestart), Privacy & Data
(Never-read apps / Never-read websites popups, run logs, open logs folder, Clear work notes),
About & Advanced (API key, dev-only "Use MistAI backend", links). Each row =
`.set-row[data-label]`: a 2-4 word `.set-name`, a one-line `.set-hint` (<= ~80 chars), its
control; small `h3.set-group` headings; `data-dep` rows dim while their parent is off; clap-only
vs "Require clap AND phrase" disable each other with a one-line reason; privacy disclosures
(`.set-disclosure`) always show. Every old element id and Api get/set key is unchanged
(`tests/test_api.py` pins each id exactly once). ABOUT ME: "Add facts" opens a popup
(`#factsModal`: one text box, Save/Cancel, Esc closes without saving, Tab trapped, focus back to
the button) whose text goes to `Api.add_my_facts`: `memory.parse_fact_lines` (one fact per line,
bullets dropped, trimmed, case-insensitive dedupe; caps `FACTS_TEXT_MAX_CHARS` 20000 (over it
nothing is saved), `FACT_MAX_CHARS` 500, `FACTS_PER_SAVE_MAX` 200) then the same
`Memory.import_facts` as the file import (`Api.import_my_facts`, the my_facts.json import, stays
callable but has no button); logs counts only; FACTS / REMINDERS POPUPS (UI stage 3; the sidebar
tiles `#btn-stat-facts`/`#btn-stat-reminders` and Settings > Memory
`#btn-manage-facts`/`#btn-manage-reminders` open the same two `list-modal` popups on the shared
popup layers): Facts = `Api.get_my_facts` (`Memory.list_user_facts`, user categories only, newest
first), search, Edit in place (`edit_my_fact` -> `Memory.update_fact`: parse_fact_lines' rules,
one line, no duplicate, keywords redone), Delete after an inline Yes/No (`delete_my_fact`, never
seeded rows), Add (`add_my_facts`); Reminders = `Api.list_reminders` (state upcoming|due|note,
`in_s`; `get_upcoming_reminders` returns the same), Add (`add_my_reminder(text, when)`:
`parse_reminder_when`, a problem = "Couldn't read that time: ..."), Edit (`edit_my_reminder(id,
text, when)`, blank when keeps the time; `Memory.update_reminder` only while `fired_at IS NULL`,
and the firing claim also needs `due_at <= fired_at`, so a reminder moved later is never fired
early), Cancel after Yes/No; `get_memory_stats` counts these same two lists, so tile and popup
never disagree; logs ids/labels only (`[Memory] fact edited|deleted (id N)`, `[Reminder] edited
(id N, time|text)`, `not edited (<label>, id N)`). MESSAGES: the switch "Ask before sending"
(`Api.get_send_confirmation`/`set_send_confirmation`, config MESSAGES SWITCH MAPPING): on =
`always` (the default since 2026-11-27; `ASK_BEFORE_SENDING_DEFAULT`), off = `when_unsure`; the
switch never selects `never` (a saved `never` is still honored and shown as off with
`SEND_SWITCH_NEVER_NOTE`); `set_ask_before_sending` keeps all three modes for scripts
(live_checks); "Remembered approvals: N" + Forget all show only when N > 0. **How much Mist
speaks** (`user_profile` `speech_level`, `Api.get/set_speech_level`; tts.py SPOKEN ANSWER BUDGET):
Quiet | Brief (default) | Normal | Full; Settings > Assistant "Speak typed answers"
(`user_profile` `speak_typed_answers`, default off, `Api.get/set_speak_typed_answers`,
`answer_speaks`): off = a typed request's answer (task, chat, screen question, filler,
"Stopping.") is shown, not said (`[Speech] <level>: said 0 of M words (typed request)`); voice
requests, questions, confirmations, errors and alerts are unchanged. Answers go through
`Api.speak_answer` (done speech via `AgentLoop._speak_done`, chat and filler replies, "Stopping.",
the generic "Completed all N phases", an unfinished task's summary as `kind="error"`); questions,
confirmations, errors (task-level: agent/network failure, not confirmed, loop stop, zero-action,
file not saved, a failed/paused plan, resume not found, busy) and the greeting call `speak()` and
always speak; `speak()` first cuts any narration (`NeuralTTS.cut_narration`: queued narration
dropped, a playing one stopped, the rest keeps its place) and below Full says
`tts.speakable(text)` (URLs -> the site name, paths -> the file name or "the file on screen", long
ids -> "the item on screen"; the chat keeps the full text; a subtitle shows what is said).
Everything else is narration (`Api.speak_narration`, tts.py NARRATION BUDGET, `NarrationGate`
reset per task): action-handler status lines ("Navigating to ...", "Searching for ...", lock
screen = major; readouts such as brightness, clipboard, window ops, reminders set, organize
summary = minor), the voice ack "On it." and the heartbeat "Still working." and planner "Resuming
...". Quiet: none (no heartbeat timer either); Brief: only "On it." when
`planner.expects_long_task(goal)` (web/message/multi-step cues; questions and "open notepad" are
short), no heartbeat; Normal: major lines only, `speakable`, at most 12 words, one per
`NARRATION_GAP_S` 8 s, never the same step twice (heartbeats keyed by count), and a line said
during an action (`_exec_sync` marks it) only if the action still runs after
`NARRATION_FAST_STEP_S` 1.5 s (`[Narration] normal: not said (fast step)`); Full: every line word
for word, as before. Narration goes on the TTS narration channel (`say_narration`; a stand-in
engine without it falls back to `speak`). A fired reminder ("Reminder: ...") is an alert and
always speaks (short at Quiet/Brief; see Reminders). The steps panel is fed by `AgentStep`, not
speech, so it is the same at every level. Logs `[Narration] <level>: said|not said (<label>)` and
`[Narration] cut N line(s) for a more important one`. `tts.spoken_answer` (answers): within
`REPLY_WORD_CAP` (brief 15, normal 30, full 60 words) said whole, else a headline of whole
sentences (`REPLY_SENTENCE_CAP` 1/2/4; never mid-sentence: a first sentence over 1.5x the cap =
`POINTER_ANSWER`), skipping list, code, long-number, link and path sentences; below Full never
URLs, paths or list items; a pointer ("I put the links on screen.") only for answers of
`POINTER_MIN_ANSWER_WORDS` 10+ words that do not already say "on screen", or when nothing else is
said; notices (briefing, research-ready, jobs) keep the older `SPEECH_WORD_BUDGET` form
(`_notice_parts`). `speak(text, kind=)` (`tts.SPEECH_KINDS`, callers use `call_speech`) logs
`[Speech] queued <kind> at <level>: N words` (counts only), then, when the line has ended,
`[Speech] spoke <kind> at <level>: N words (8.4s)` or `[Speech] <kind> NOT spoken in full: <what>`
(tts.py WHAT BECAME OF A LINE: `say()` returns a `SpeechReport` that ends once as played, cut,
silent or failed; played = all of the audio went to the sound device in about its own length; a
muted PC is not detected). `speak()` also cuts errors, alerts and Welcome home
lines to whole sentences within `KIND_WORD_CAP`; confirmations and questions are never cut. The
full text stays in the chat and the panel. The model's short line is done's parameter (`- done
<spoken line>: ...`; a done-check caveat replaces it); Brief/Normal add a one-line
`speech_budget_note` to the task's first message, never the system prompt; no second model call.
The model line is used only when it has no more words than the answer it shortens (else the answer
is said, cut). Logs `[Speech] <level>: said N of M words` (`(model line)` when it was the source,
`+K-word pointer` when a pointer was appended: N counts every word said, so it can exceed M only
then). Every Talk press (button, orb, shortcut) and Stop cut speech off; the answer panel shows
"Stop talking" (`PanelBridge.stop_talking`) while Mist speaks. **Subtitles** (Settings > General,
`#sw-cap` and the left-column button `#ctrl-caption`; `user_profile` `subtitles`, default off,
saved; `Api.get_subtitles`/`set_subtitles`, `toggle_captions` = the old name; needs the floating
orb, the row dims without it): `Api._show_subtitle`, called only by `speak()` and
`speak_narration()` after the speech level's cut, sends exactly the words said to the orb's
`subtitle` panel kind (`SUBTITLE_KINDS`, display-only, hardened and capture-excluded like every
panel, held `SUBTITLE_S` 4 s after the speech ends, shown with Task panels off too); nothing at
Quiet, never while a question is open (`waiting_scope` counts `_question_open`; the waiting signal
also clears the panel), never the model's reasoning, the task text or step details. The old Tk
caption window and all its call sites are gone (`core/caption.py` keeps the Tk root, splash and
click marker). **Talk shortcut** (config TALK SHORTCUT, `live_state.TalkHotkey`;
`Api.get/set_talk_shortcut`, `capture_talk_shortcut`; row `talk_shortcut`, default `alt+m`, or
`off`): RegisterHotKey with MOD_NOREPEAT on its own message-loop thread (no keyboard hook, no
focus taken), presses within 0.35 s ignored; a press = `talk_from_shortcut` = `push_to_talk` (a
refusal shows the same note; during a task it talks to the task, see The user steps in). Settings:
Change (captures the next combo; the current one is released meanwhile), Reset to Alt+M, Off.
`validate_shortcut` needs a modifier + one key and refuses Win combos, Ctrl+Alt+Del,
Alt+F4/Tab/Esc/Space, Ctrl+C/V/X/Z/A/S... with a reason; a combo another app holds = "<combo> is
in use by another app. Still using <previous>." (nothing saved, the previous one stays). Started
in `main()` after `start_listening_at_launch`, stopped at exit; logs `[TalkShortcut] registered
<label>|off|<label> not registered (error N)`.

### Conversation panel

(`ui/html.py` ONE BLOCK PER TASK; tests: `tests/test_voice.py` VOICE TURNS / ONE BLOCK PER TASK,
node page harness in `tests/test_api.py`). One Mist message per task (`.msg.assistant.turn`,
`newTurn`/`finishTurn`; the page's `turn`): while it runs a live status line (`handleAgentStep(n,
action, param, speech, label)`: Python's `_on_step` sends `floating_orb.chat_step_label` (the
orb's step names; confirm/ask_user = "Asked you", refused = "Skipped a step") and empty
parameter/speech, and never the `done` step); when it ends (`showResult`) a "N steps" chip
(`.turn-chip`, `aria-expanded`) that opens the step list (repeats folded as ×N), then the answer
(a failure Mist explained = the answer with the failed look; a recap below it). No step card, no
done card, no "Completed in N steps" line. A chat-route reply is a block with no chip. A
confirmation or ask_user question shows once in its own bubble
(`showConfirmPrompt`/`showAskUserPrompt`, unchanged) plus the orb's waiting panel; the block moves
below it at the next step so the live line stays last. A `still_running` block is closed by
`syncBusy` once Python says idle. Welcome home's line and recap are one block. All text is
`textContent`. Every Python-called page function keeps its name and argument order.

### Welcome home

(`core/greeting.py`, pure/read-only parts; `core/api.py` WELCOME HOME section,
`WelcomeHomeActionsMixin`; tests: `tests/test_api.py`, `test_voice.py` (phrase, spoken trigger,
CLAP sections), `test_memory.py` (WORK NOTES), `test_orb.py` (note panel)). A fixed routine
OUTSIDE the agent (no action, nothing in the system prompt): on the trigger phrase it speaks the
response, opens the **open list** in order (greeting OPEN LIST, Api WELCOME HOME OPEN LIST;
setting `open_items`, at most `OPEN_MAX_ITEMS` 5, default `[{"kind": "vscode"}]` = the old
behavior; `WELCOME_OPEN_GAP_S` 0.6 s between items; a failed item never stops the rest;
`[WelcomeHome] opened N of M items`, counts only) and shows a recap. Kinds: `vscode` = the last VS
Code project (`_welcome_open_vscode`: switch if open, else Code.exe + the noted folder, else the
Start-apps `open_app`; its failure is said plainly and added to the chat line; when Windows
refuses focus, `_vscode_focus_fallback`: Code.exe `--reuse-window <folder>` (3 s wait), then
`flash_taskbar_button`, then `VSCODE_NO_FOCUS_SPEECH` "VS Code is open but Windows wouldn't bring
it forward."); `app` = a name the open_app resolver knows (a window, App Paths or Start apps,
checked when added and before opening, so never the Start-menu typing fallback; a browser name
launches the user's browser, not MistAI's); `folder` = an absolute path, opened in File Explorer
only while it is a directory; `url` = http/https only (`greeting.url_problem`), through
`open_url`. Other items' failures add one `Couldn't open <label>.` line to the recap. The switch
`sw-wh-vscode` / key `open_vscode` is now labelled "Open my list and recap" (off = nothing opens;
the recap still shows). Settings: the list (Up/Down/Remove send the reordered list to
`set_welcome_home`, which can only reorder or drop: `greeting.reorder_open_items`),
`add_welcome_item(kind, value)` (shape, cap, repeats, then exists here), `pick_welcome_folder`
(pywebview folder dialog), `get_welcome_open_apps` (Open apps names). **Recap shows** (`recap` =
{notes, reminders, unfinished}, all on): `greeting.welcome_recap` = `recap_text` ("Last time: P
(branch). Last commit: S (hash). N files uncommitted.") + the briefing's `task_lines` (pending
reminders, the unfinished task) + the failure lines; git is read only when work notes are on (the
VS Code item uses the saved folder). Shown in the chat and a closable `note` panel kind (`NOTE_S`
20 s; shown with the floating orb even when Task panels are off; hidden by fullscreen like the
others). Spoken: the response + "You were in P." when work notes are on (details only with "Speak
recap details"). Settings (one `user_profile` JSON row `welcome_home`, `greeting.DEFAULTS`):
enabled (on), preset I'm home | Daddy's home | Mommy's home or a custom phrase (only the one in
use listens), per-trigger response, open VS Code and recap (on), speak details (off), "Listen at
launch" (`listen_at_launch`, off: `start_listening_at_launch` turns listening on), clap-only mode
(off), "Require clap AND phrase" (`clap_and_phrase`, off; turning it or clap-only on turns the
other off, both saved on = clap-only), clap sensitivity low|medium|high, Clear work notes.
Matching (`phrase_matches`): whole utterance, exact tokens after normalization (apostrophe
variants, contractions, fused forms: daddy's = daddys = daddy is; no "Mist," lead-in); typed/PTT
in `ask_mistai` before the router (busy = `WELCOME_BUSY_SPEECH`), and in the listening loop
(`_welcome_trigger`). **Recording** (every listen): each recognizer goes through
`api.keep_whole_speech` (fixed threshold between calibrations, `config.SPEECH_PHRASE_THRESHOLD`
0.1 s): the library's climbing threshold cut off quiet last words, and its 0.3 s minimum dropped
"no". **Listening** ("Listen for Welcome home", opt-in): there is no general wake word (no "Mist,
...", no spoken stop); `_google_wake_loop` waits only for the Welcome home phrase and double claps
(`[Listen] waiting for the Welcome home phrase (and claps)`), does not open the mic or send a clip
while a task runs (`[Listen] clip not sent (task running)`), and drops anything else. The runtime
flag `Api.wake_word_active` is never saved; at launch it equals "Listen at launch"; it is the
single source for the switch, the header chip and the orb's green rim (`data-wake`), which follow
it through `is_agent_busy().listening` on every poll. When the routine runs from any source with
listening on, `_listen_off_after_welcome` turns it off (`[Listen] off after Welcome home`; the
saved setting is untouched, no timer). One trigger gate for all four sources (`Api._welcome_gate`,
pure `greeting.TriggerGate`; `run_welcome_home` for typed/PTT, `_welcome_trigger` for wake/clap):
a trigger heard within `MERGE_S` 45 s of a run's start joins it (nothing runs, nothing reaches the
router or the model; a wake-loop phrase is judged by its clip end, so a slow transcription still
counts; a claimed run that could not start is released), so clap + phrase is one run; "Require
clap AND phrase" runs only when a clap and the phrase are within `COMBO_S` 6 s, either order (a
lone typed/PTT phrase shows `WELCOME_WAIT_CLAP_SPEECH`, not spoken; a lone clap is given up
`COMBO_EXPIRE_GRACE_S` 3 s after its window (`TriggerGate.expire`, via `Api._welcome_after`, a
daemon timer), so a phrase transcribed late still joins it: `[WelcomeHome] phrase not heard within
6s (clap only), no run`, and the first time per session the chat line `WELCOME_CLAP_ONLY_NOTE`
"Heard the clap but not the phrase" (page `handleSystemNote`, never spoken)). Input clipping
(`greeting.ClipWatch`): the peaks of detected claps and of every listen clip (wake loop,
`_listen_once`), dBFS numbers only; 3 of the last 10 within 0.1 dB of full scale = clipping:
`[Mic] input clipping detected|stopped: N of the last M peaks at full scale (session: clap A, clip
B)` and Settings > Voice & Listening shows `greeting.CLIP_HINT` under the listening row
(`#clip-hint`, `Api.get_input_clipping`, read when Settings opens); the first time clipping starts
in a session the chat also shows `greeting.CLIP_CHAT_NOTE` (`Api._clip_chat_note`,
`handleSystemNote`, never spoken, logged `[Mic] clipping note shown in chat`). Logs `[WelcomeHome]
merged <source> into the run already in progress (Ns ago)`, `waiting for the clap|phrase (...)`,
`clap and phrase Xs apart: running via <source>`. Work notes (row `work_notes`, capped, < 1 KB;
written only when something but the `updated` stamp changed, else `[WorkNotes] unchanged (...)` at
most every 10 min): VS Code's last folders from `%APPDATA%\Code\User\globalStorage\storage.json`
(paths only), the project from VS Code's title only while VS Code is in front (polled every 20 s,
saved at most every 5 min and at exit), git branch / last commit hash+subject / uncommitted count
via `git --no-optional-locks` (3 s timeout, read-only, no safe.directory override: an unsafe-owner
repo is skipped); never screenshots, page or file contents, typed text or other apps' titles. Wake
calibration: a recalibration forced by untranscribed clips raises freely but lowers at most
`WAKE_RECOVER_STEP` 10% and never below `WAKE_FLOOR_SHARE` 75% of the startup value (`[Wake]
Calibrated ... (clamped: measured M, held at N (floor ...))`); `[Wake] N clips sent this session`
every 10th clip sent to speech-to-text and when listening stops. Clap detector (`ClapDetector`, 10
ms frames, numbers only): two bursts under 80 ms, 0.2-0.9 s apart, quiet 0.5 s before and after, 3
s refractory; `ClapTap` wraps the wake loop's own stream (no second stream, nothing saved, no
network); a fired clap or a clip of clap-like bursts only is never sent to speech-to-text;
clap-only mode never calls it (1 s mic slices, yields to push-to-talk). Logs labels/counts only:
`[WelcomeHome] matched (preset|custom|clap) via typed|voice|wake|clap`, `[WorkNotes] saved (...)`,
`[Clap] detected peak=..dBFS gap=..s`, `[Clap] cost: avg X ms per chunk`. **Release-docs privacy
note** (shown under the listening switch): "While listening, loud sounds are sent to the speech
service to detect the phrase." (clap-only: nothing is sent).

### A push-to-talk press

(`stt.PressRecognizer`, `Api._listen_once(ptt=True)`; tests: `tests/test_voice.py` NOTHING SAID
AFTER A PRESS IS LOST). The clip is ALL audio from the first chunk the mic delivers, never
trimmed, and nothing is measured first (the library's `adjust_for_ambient_noise` throws its audio
away and `listen()` keeps only 0.5 s from before the first loud chunk: that lost the start of
sentences over music). The end (2 s without speech) and "nothing said" come from the bundled
Silero detector (`stt.VOICE`, both engines, loaded in the background), or loudness (`speech_bar`)
until it is loaded. "Listening" (page, both orbs, `_ptt_mic_live`) shows at the mic's first sound,
not when it opens: a Bluetooth headset sends nothing for up to 2 s, and words said then cannot be
recorded. The Welcome home loop hands a press its open mic (`_MicHandover`). Confirmation listens
use none of this.

### Speech engine

(`core/stt.py`; tests: `tests/test_voice.py` ON-PC SPEECH ENGINE; conftest pins Google and a fresh
engine for every test). Settings > Speech "Speech engine" (`user_profile` `speech_engine`):
`local` (default; faster-whisper base.en, int8, CPU) or `google`. Every listen goes through
`stt.transcribe`; audio reaches Google only while Google is selected, and there is no fallback: a
load failure raises `LocalUnavailable`, is said once (chat + voice, "switch to Google"),
push-to-talk is refused and a voice confirmation / ask_user waits for a typed or button answer.
The model loads once in the background (`Api.start_speech_engine`), with `MODEL_START_ENV` set
only for that start (`CT2_USE_MKL=0`: with MKL it committed about 1 GB). `judge` decides what was
heard: the Silero detector must find speech (noise never reaches the model), then the model's
scores; an answer listen (every non-push-to-talk listen) that is not a plain no needs the stricter
bar, so noise or doubt is never a yes. Name hints (commands only, never answers or the wake loop):
the people the user messaged, names from saved facts and installed apps, built at run time, never
logged. The people (`stt.py` PEOPLE THE USER MESSAGED) are the last 10 names `quick_message` sent
to, as the open chat spells them, in the memory.db table `messaged_people` (never `user_profile`, which
holds no contact name); nothing but the hints reads it. A clip whose text holds one of them must be clear speech (the answer bar), and text that
is only such names must be clear speech without the hints too, else nothing was heard. The text is
never changed afterwards. Hints go in as `initial_prompt`: `hotwords` measured worse. PyAV is stubbed at
import and excluded from the build. Model files: `MistAI_STTModel/faster-whisper-base.en/`
(gitignored; CI downloads it) or `~/MistAI/models/`.

### Provider health

(`core/config.py` PROVIDER HEALTH; tests `tests/test_agent.py` PROVIDER HEALTH): startup logs
`[Models] provider chain: Nova (primary URL, key yes) > Nova (fallback URL) (configured) > Flux
(primary URL)`; agent, planner and hotkey failures log a category (`rejected the key (401/403)`,
`is rate limited (429)`, `server error (5xx)`, `timed out`, `network error`); `PROVIDERS` benches
a route that rejected the key for the session (`set_api_key` resets); a 5xx on the first route
(not the router) is retried once after `SERVER_RETRY_BACKOFF_S` 1 s; an agent call the backend
timed out (`code: provider_timeout`, its limit 55 s, ours `AGENT_CALL_TIMEOUT` 65 s) goes straight
to Flux; all routes failed = `all_failed_speech`: `KEY_REJECTED_SPEECH` /
`MODEL_SERVICE_DOWN_SPEECH`, else the busy/network sentences (`[AgentLoop] all models failed --
told the user (<label>)`).

### LLM backend

Router, planner and agent calls share one kept-open connection (`config.backend_post`: no cookies,
TLS on, replaced after `SESSION_IDLE_S` 30 s idle; a replaced `requests.post` is still honoured,
so test fakes and the stub fence work). All LLM calls go over HTTP to MistAI's own backend
(`mist-ai.fly.dev` / `api.mistai.org`), not a provider SDK. `core/config.py` picks the URL and
fallback (`APIKeyManager`) and holds the models, the only place they are chosen: `MODEL_CHOICES`
`gemini` (Nova, `DEFAULT_MODEL`) and `mistral` (Flux), sent as the request's `"model"` field.
There is no picker: `Api.current_model()` is always Nova (`Api._model_override`, set only by
`live_checks --model`, is for testing), and a saved profile `model` row from the old picker is
never read or written (left in place). Every router, planner, agent and hotkey call tries
`model_chain(current_model())`: Nova (today's URL fallback, except a 429 skips it), then Flux once
on the primary URL after an HTTP error (never after a timeout or network error), then the existing
error path. `describe_api_error` names no model ("The service is busy right now (HTTP 429…). Try
again in a moment." / "The service request failed (HTTP N…)."). Logs `[Label] Nova HTTP N, trying
Flux`. Vision uses Cohere directly (`core/screen.py` `CohereVision`, `command-a-vision-07-2025`),
never these ids.

### Request flow

`Api.ask_mistai` → conversation layer → `PlanRunner` (`core/planner.py`) → `AgentLoop`
(`core/agent.py`) → `Executor` (`core/executor.py`) → `Api._exec_sync` → `_act_*` handler.
- `ask_mistai` handles, in this order and with no model call: typed stop, the Welcome home phrase,
  "resume X", a saved routine's exact name/trigger (V2 below), the fixed filler replies. Then,
  unless an agent is busy or a resume matched, `core/planner.py` `try_chat` makes one small
  `planner._llm` call that returns `{"route": "chat"|"task", "reply"}`. A chat reply skips the run
  gate, minimize, vision and planning, is stored with `memory.add_conversation`, and is spoken
  only in voice mode. Everything else goes to the agent unchanged. It logs `[Conversation]
  route=chat|task in X.XXs`, plus a label when the agent got it without a model decision:
  `(timeout|no reply|unparsable|no chat reply|error)` (read router latency and timeouts there).
  With no answer after `MISTAI_CHAT_TIMEOUT` a second call runs beside the first for up to
  `CHAT_RETRY_TIMEOUT` more (`_ask_twice`; the slow call is kept, the first usable answer wins;
  `router timed out after 5.0s -- retrying with 8.0s`, label `retry`); when neither answers it is
  decided locally by `planner.looks_like_action` (an imperative verb after a Mist/please/can-you
  lead-in, or a URL, path, file name or my-screen/files mention): the agent (`local:
  action-like`), else the spoken `CHAT_SLOW_REPLY` (`local: conversation`). Any other failure
  still routes to the agent. Route `"screen"` (a question only about what is visible now;
  `planner.parse_screen` takes only an explicit value, and `screen_question_ok` sends it to the
  agent anyway when the message has an action word other than
  show/read/check/look/find/list/search) goes to `Api.answer_screen_question` (api.py SCREEN
  QUESTION): refused while a task runs or when the window in front is never-read; the window's
  text (Playwright page text, else `foreground_uia_text`, 2000 cap) plus up to 3 other titles
  answer with ONE `_llm` call (label `ScreenQ`, scrubbed, injection note) when
  `text_is_sufficient` and not visual, else ONE vision call on a FRESH masked capture
  (`WindowWatch.fresh_frame`, never a buffered frame); stored like a chat reply, spoken only in
  voice mode. Logs `[ScreenQ] answered from text|vision in Xs (N chars)` / `refused
  (never-read|busy)`; the router prompt grows by `_SCREEN_RULE` (~109 chars), the system prompt
  not at all.
- `make_plan` sends simple goals (and questions) straight to the agent with no planning call.
  Other goals become a small DAG of phases (`PlanNode`). A failed phase blocks only its
  descendants. Progress persists via `core/memory.py`, so tasks resume by name ("Mist, resume X").
- `AgentLoop._loop` runs one phase step by step. The model returns one JSON object per step
  (`{"action", "parameter", "speech", "thinking"}`) parsed by `_parse_cmd` (non-strict JSON, so
  raw newlines in strings pass; the first complete object in the text wins, prose or a second
  object around it ignored; anything else → `parse_retry`, logged `[Reply] unparsable
  (empty|prose|truncated|invalid-json|no-action, N chars)` plus the first 300 chars under verbose
  logs, and the retry note `PARSE_RETRY_NOTE` says which; counted per session by label: `[Reply]
  unparsable #N in a row (<label>) -- retrying with a note`, `recovered after N ...`, `gave up
  after 3 ...`). With `MISTAI_BATCH_STEPS` (default on) a reply may instead carry `"steps"`: 2-4
  of `open_app`/`switch_app`/`type_text`/`press_key`/`hotkey` (`config.BATCHABLE_ACTIONS`); the
  steps form is shown in RESPONSE FORMAT (the prompt's last block) and the closing message asks
  for "one action, or a steps list"; a bare JSON array of such steps counts as a batch. Every
  reply logs `[Reply] shape=object|steps|array of N|text|...` (content-free). Steps 2+ skip the
  screen read and the model call but run the same loop body (guards, confirmation and Enter rules,
  `Executor.run`, observation). The rest is dropped (an observation lists it) after any failure,
  refusal, No, or when the phase's app left the front. A partly bad list (steps object or bare
  array) runs its longest batchable prefix of 2+, else its first step alone as a single action
  (every gate unchanged); the steps after it never run and `BATCH_DROP_NOTE` tells the model which
  and why once the run part ends. Only a list with no usable first step is a `parse_retry` with
  `BATCH_RETRY_NOTE` naming the reason; the log says `[Batch] malformed steps list (<label>) --
  running N of M steps | parse retry` (labels: not-json, not-objects, too-few, too-many,
  missing-field, bad-parameter, mixed-form, non-batchable-action <menu id or unknown>).
  `_build_system` builds the prompt: action menu, `WORKSPACE` context, screen context, known
  folders, recent conversation.
- `Executor.run` is the single execution path: it reroutes UIA actions to OCR when a browser has
  focus, calls `_exec_sync`, waits the tool's settle time, runs the ground-truth verifier, scores
  confidence, and escalates to `fallback_tools`. Handlers report detail text via
  `api.last_result_text`.

### Adding or changing an action touches three places

1. `core/tools.py`: a `_T(...)` `ToolSpec` in `SPECS` (settle, confidence,
   destructive/confirmation flags, fallbacks, `verifier`, and `result_chars`) and its `_PLAYBOOK`
   entry (`purpose`: the one menu line; `args`: the exact parameter format, separators verbatim;
   `limits`; optional `example`; optionally an `_ARG_RX` structural check). The prompt's AVAILABLE
   ACTIONS list is generated from it (`action_menu`), one line per action; `describe_action`
   returns the full entry; `tests/test_agent.py` (ACTION PLAYBOOK section) fails when SPECS, the
   dispatch and the menu drift apart.
2. `core/api.py` `_exec_sync`: the `elif action == ...` dispatch to an `_act_*` method (the method
   may live in one of api.py's mixin classes).
3. `core/executor.py` `VERIFIERS`: optional ground-truth check.
Rules that concern more than one action stay in `core/agent.py` `_build_system`. An unknown action
name gets the closest names and the best match's entry; a parameter failing its `_ARG_RX` still
runs, and its observation carries the entry.

### Safety gates

`core/authority.py` `decide()` is the agent gate's one decision (whether to ask, the reason id,
the question); it reads `ToolRegistry.requires_confirmation`, `is_destructive` and
`command_is_mutating`. `tools.REASON_POLICY` gives each reason a tier: `floor` (always asks),
`uncertain`, or `auth` (the user's own words may answer it). The agent and the planner ask through
`Api.ask_confirmation`: the chat shows the question with Yes/No buttons (a click beats a spoken
answer; voice mode also listens), an unclear answer gets one retry, then the phase ends (fail
closed). A voice question no engine could speak (`NeuralTTS.dropped` changed, `tts.dropped_count`)
keeps its full typed-answer wait: a confirmation listens, then waits for a button up to
`CONFIRM_TEXT_TIMEOUT`; an ask_user question goes on screen (`Api._answer_unheard_question`: the
typed prompt, a spoken answer still counts) for 60 s. Decline guard (`core/agent.py`): a no to a
confirmation, or a plain no to an `ask_user` question (`is_decline_answer`: a no with nothing
else, so "no, use Documents" is an answer), is final for that action / question and any
near-identical rewording (`near_repeat`, ratio 0.85) in the phase: a repeat is refused with an
observation, never asked; the second no in a phase ends it (`DECLINED_ERROR`,
`declined_twice_speech`: says what was declined and whether earlier steps ran). quick_message:
when the chat header vision read is a close match (`recipient_match`) but
`config.recipient_differs` from the requested name (case, spaces and punctuation ignored), every
send mode (always, when_unsure, a saved never) asks `AgentLoop._send_question` "You said X; the
open chat is Y. Send '...' to Y on app?" (`Api._qm_open_chat`; `_send_gate`'s hook in when_unsure,
else `_send_name_state` / `Api._send_name_confirm`; no hook = nothing typed, fail closed); an
exact or case/space/punctuation-only match never shows both. In when_unsure a send is not asked
about only when one thing the user said (`authority.user_send_words`: the request, an answer, or,
once the user corrected the task, only that correction) holds both the recipient and the message,
and the match is exact. Exact also needs nobody else in the search list to have that name: with the
switcher still open, `Api._qm_only_match` reads the whole visible list
(`config.search_results_verdict`: each row is PERSON, GROUP or UNCLEAR; the top one must be a
PERSON whose display name or username is exactly the name said, and no other row may be exactly
it: display name, username or chat title; "Sam Smith", "Sam, Alex" and "Team Sam" don't count for
"Sam"; one extra vision read, in when_unsure only, since always has asked already). A second row
of that name, an unclear top row or an unreadable list =
asked. Rows scrolled out of view are not seen. Log: `[QuickMessage] results check: <label>`.
quick_message readiness: an app Mist had to open is waited for (`Api._wait_app_ready`, up to 25 s:
in front, with 3+ named controls on two looks; a splash has none; `[AppReady]`), the pasted name
is waited for in the focused field (`_qm_wait_pasted`), the top result is read again until it
matches or repeats (`_qm_read_name(settle=True)`), and the search is opened at most twice. Before
every key the app must be in front, else NOT SENT. (2026-12-28: after a launch the
first look saw the window behind Discord's loading one.) A row or header with a display name and a
username is one person: vision gives the username on its own `USERNAME |` line and
`config.chat_match` needs one of the two to be exactly the name said (a username ignores only case
and a leading @; close = no match); the opened chat's header may show the row's other name, but a
different username is another person.
SECRETS IN OUTGOING TEXT (`authority.outgoing_secret_kinds`, `config.outgoing_secrets`): the one
check for every way text leaves the PC. What looks like a password, key or card number always asks
(`secret_outgoing`, floor), also when the user gave the value themselves, and the question names
only the kind. Every action is checked unless `authority._STAYS_HERE` lists it (a new action is
covered from the start); typing and pasting into the phase's own safe app stays here
(`enter_target_is_safe`). A paste chord checks the clipboard (unreadable = asks). A run_command
question keeps its usual text with the value as `[hidden]`. Background research, which has no agent
step, asks through `Api._secret_may_leave`. Text is also read URL-decoded, and a card number is
found next to other digits. Not found: a bare password (no shape) and a value split over several
steps. `press_key`/`hotkey` Enter, send chords and type_search
name the front window in the question (`Api.input_window_title`, never-read label respected); a
yes counts only while the same window is in front (`same_window_title`, unread counts ignored;
else `SEND_WINDOW_CHANGED`). `press_key` Enter/Return asks unless `Api.enter_target_is_safe()`:
the app this phase opened or switched to is in front and is not a browser, messaging, mail or
terminal app (`ENTER_CONFIRM_APPS`) or MistAI itself; Delete always asks. Regression tests pin
this: run them after touching the agent, tools, or Welcome home phrase matching. A confirmation
with a long detail (every run_command; else a command, path or message over `CARD_LONG_CHARS` 60
or multi-line) also carries display parts built in code (config CONFIRMATION CARD DATA;
`AgentLoop._confirmation_card`, `guard.hold_card`; sent as `setConfirmCard` before
`showConfirmPrompt`, and on the orb's waiting signal): short question, warning, folder line and
the whole detail in a scrolling box; the question string (spoken, answered, tested) is unchanged.

### Outside text and the gates

(safety batch 2a; tests: `tests/test_confirmations.py` SAFETY BATCH 2A). A per-task flag
(`config.UntrustedContext` on `Api._untrusted`, private so the JS bridge never reaches it;
`task_untrusted`/`mark_untrusted`/`clear_untrusted`; cleared by `PlanRunner.run_goal`/`resume` at
start and end) is set when outside text enters (`agent.untrusted_result_source` /
`untrusted_context_source` / `untrusted_convo_source`): browser_* results, open_url/resolve_video,
read_screen_text, analyze_screen, get_clipboard, check_email, inspect_file, run_command output
except the plain tier, PAGE TEXT / Vision / EXACT UI TEXT contexts, the user's Firefox list,
research items or turns in the conversation block. Not counted: titles, Open apps, native control
names, find_file names, and EXACT UI TEXT / read_screen_text of the phase's own non-risky app
(`enter_target_is_safe`). `recall` flags it too when it returns a fact saved from outside text.
Logs `[Untrusted] task flagged (<label>)` / `cleared (...)`. `run_command` (`tools` RUN_COMMAND
READ-ONLY ALLOWLIST, `command_needs_question`; every pipeline piece is checked; ; && ||
redirection, backticks, $( ), grouping, typographic quotes, non-allowlisted pipe targets and
file-writing options (`-o`, `--output`, `-Out*`, `/out:`, git `-c`/`-C`) ask): mutating or a long
timeout asks as before; otherwise only `command_read_only_tier` "plain" (listing, Test-Path,
Get-Location, version checks, arithmetic, `(listing).Property`) or "read" (Get-Content,
Select-String, git status/log/diff/show, processes) runs unasked, and a flagged task runs only
"plain" unasked; anything else asks with the command (300 chars). File writes (`tools` FILE WRITE
TARGETS, `write_verdict`; write_file, patch_*, save_file_as): Startup folders, system folders and
program/script extensions (and desktop.ini / autorun.inf) are refused (`[WriteCheck] refused
(<label>)`, BLOCKED observation) unless the user's request names the file (then asked); a
disguised path (`disguised_path`: `a.bat::$DATA` streams, `\\?\` prefixes, admin shares, device
names, invisible/reversing characters, trailing dots or spaces) is always refused; overwriting, a
path outside `Api._work_folders()` (Documents, Desktop, Downloads, the open project,
`MISTAI_WORK_FOLDERS` ";"-separated extras; the scenario harness sets it to each scenario's temp
folder and restores it) or a flagged task asks. **New files the user asked for** (tests:
`tests/test_confirmations.py` NEW FILES THE USER ASKED FOR, AND LOCAL PAGES): the reason
`write_flagged` has tier `auth`: a write_file/save_file_as of a NEW ordinary file in a work folder
is not asked in a flagged task when `tools.user_asked_new_file` finds a create verb plus the
file's name, or its folder and kind, in `Api._user_words` (the request and ask_user answers, never
a plan or page text); one path per request (`_asked_file`). For file writes and local pages only,
`config.write_untrusted` also counts answers carried over from outside text
(`conversations.outside` 2|1|0, `Api._carried_outside`; a continued/resumed task = 2). "Turn that
into an html page" (`_TO_PAGE_RX`) also counts, page files only, no folder needed; opening that
page still asks. A run_command that only writes its own text to a file
(`tools.command_writes_text_file`) goes back once per phase (`WRITE_ROUTE_NOTE`, `[WriteRoute]`),
then asks as before; one that only reads one file goes back once for inspect_file when it would
ask in a task with no outside text (`command_reads_one_file`, `READ_ROUTE_NOTE`). One that only
starts one app by name (`command_starts_one_app`: no path, arguments or other switches) goes back
once for open_app in a task with no outside text, unless open_app was already tried
(`OPEN_ROUTE_NOTE`, `[OpenRoute]`); sent again it asks as before. One that only looks for a named
running program goes back once for watch_window (Watching a window). One that only
opens one local page open_url accepts is run as open_url (`command_opened_page`,
`AgentLoop._page_opened_by`, `[FileRoute]`), so the clean-page rule decides. write_file creates
new files exclusively (one that just appeared is never replaced) and reports lines and bytes.
Local pages (tools LOCAL PAGES): `open_url` opens an existing .html/.htm in a work folder with
`os.startfile`, anything else local = `NOT OPENED`; open_url/browser_navigate of a local page asks
(`open_outside_page`, floor) unless its sha256 is in `user_profile` `clean_pages` (written by
write_file with no outside text in the task or conversation), so the user's own, downloaded,
command-made and later edited pages ask too. `remember` asks (showing the fact) only in a flagged
task; `Api._act_remember` caps one line at `FACT_MAX_CHARS` and stores `facts.source` =
user|outside (`memory` FACT SOURCES; migration: old rows = user; editing in the popup makes it
user); outside facts never reach `_ownership_sources` (`recall_facts(user_only=True)`), so not the
Ownership block, URL CHECK or the facts label; the Ownership block JSON-quotes facts; the Facts
popup tags outside facts. Every `routine save` asks (`Api._routine_save_preview`: name, step
count, first step; "already exists ... Replace it"; a save the action would refuse is not asked).
Send chords (`tools.SEND_CHORDS`: ctrl/ctrl+shift/ctrl+alt/meta+enter, alt+s) via
hotkey/press_key/browser_press_key ask like Send. Logs `[Confirm] asking (<label>)`.

### Destructive guard + audit trail

(`core/guard.py`, `core/audit.py`; tests: `tests/test_confirmations.py` DESTRUCTIVE GUARD / AUDIT
TRAIL sections). `Executor.run` calls `guard.gate` right before `_exec_sync` (after
`Api._guard_prepare` brings the phase's app to the front for key actions, so the probe reads the
window that gets the keys). `read_ui_context` (thread, 0.8 s) reads the real foreground window,
the focused element's UIA type/name/password flag and, for a dialog-like window (`#32770`, an
owned window, or at most 900x500 without a maximize box), its text and button names
(`read_controls`). `classify` (pure; fed fakes in tests) holds: (a) Delete / Shift+Delete /
Ctrl+Delete while focus is a list/tree/data item (never in an Edit/Document; nothing known = left
to the agent's gate; Shift+Delete with unknown focus is held); type_text/type_search while focus
is such an item (its Ctrl+A + Delete would hit the selection: the cause of the VS Code "delete
'Mist.AI'" dialog) or a destructive button are **refused outright** (`NOT SENT`); (b) clicks
(uia_click by name or by number via the numbered row's real name, click_on_text, click_nth) on a
control matching `DESTRUCTIVE_NAME_RX` (delete, remove, erase, uninstall, discard, recycle,
permanently, overwrite, reset, don't save, empty recycle bin, clear data, format disk...; plain
Clear/Format/Replace are not), Enter/Space with such a control focused, and Enter/Space on a
dialog with a destructive button when focus is that button or unknown; (c) a dialog whose own text
matches `DESTRUCTIVE_TEXT_RX` (button names excluded, so "Don't save" never makes Save
destructive): any input but backing out (Escape/Tab/arrows, alt+f4, Enter/Space on a focused
Cancel/No/Close, a click on one); (d) `run_command`/file tools touching a protected location. For
run_command (`classify_command`, GUARD STATEMENTS AND THE FOLDER EACH RUNS IN) relative paths
resolve from the folder each statement really runs in: the start folder (home or `[in=]`), then cd
/ chdir / sl / Set-Location / pushd / Push-Location with a literal path (Pop-Location goes back);
a change it cannot follow (variable, sub-expression, `cd -`, Env:, inside a pipeline or script
block) makes the folder unknown and a later delete asks (`unknown folder`); a delete that names no
path (`Get-ChildItem -File | Remove-Item`) acts on its folder; any statement off the read-only
allowlist that resolves inside MistAI's own folder (`own_folders`: the source folder, the exe's
folder when built) gets the strong `mistai folder` hold ("That can break MistAI", protected, so
asked twice). Protected locations (`protected_entries`, cached 30 s; config `PROTECTED_*`,
`MISTAI_PROTECTED_PATHS` ";"-separated extras): trees (anything inside) = this repo, its siblings
whose letters start with `mistai` (other repos, backup zips, quarantine), `~/MistAI`; roots (the
folder itself or an ancestor, only for deleting/moving verbs) = the profile, drive roots, known
folders (registry, OneDrive-aware), OneDrive roots, cwd, the workspace project root; wildcards
match child names; relative args resolve against cwd only when they exist; destructive git uses
cwd / `-C`. A dialog's quoted name or a selected item's name equal to a protected folder's name
counts too. A held action asks through `api._guard_ask` (AgentLoop sets it around each executor
call: `_guard_answer` = the normal Yes/No prompt + voice, one retry on unclear, anything but yes =
no; the agent's own gate uses the guard's question when both would ask and then sets
`_guard_preapproved`, so one question); a protected location always asks a second time naming the
path. Unattended (`MISTAI_UNATTENDED=1`, set by run_scenarios and live_checks) refuses every hold
without asking, even after a scripted yes. Not run = `BLOCKED: this would <what>; ...` (method
`guard`, a failure the repeat-failure guard counts, never escalated to a fallback); approved =
runs once. Logs fixed labels only (`[Guard] held (<reason>)`, `blocked
(denied|unattended|no-prompt|stopped)`, `approved: runs once`). `tools.command_is_mutating` also
flags (`command_has_extra_mutation`) destructive git (clean, reset --hard, checkout -- ., restore,
rm, push --force, branch -D, stash drop/clear...), `Remove-*`/`Uninstall-*`/`Clear-*` cmdlets (not
Clear-Host), uninstallers (winget/choco/pip/npm... uninstall, msiexec /x), `New-Item -Force`,
Tee-Object, Expand-Archive, `-OutFile`, curl/wget -o, cipher /w, diskpart, vssadmin, sdelete,
icacls /reset..., and inline delete calls in python/node one-liners. Not covered: what a script
file or program does (`python x.py`), drag and drop (no action exists), in-window (non-top-level)
Electron dialogs whose focus is not on a button, browser_* (DOM; browser_click keeps the old text
regex). Audit trail: `audit.jsonl` (`config.audit_path()`, `MISTAI_AUDIT_PATH`; default
`~/MistAI/audit.jsonl`), one line per executed or blocked action from `Executor._audit`: ts, tool,
full args (`scrub_outbound` applied; typing into a password field only as a length), window,
control, result ok|failed|blocked|refused, detail (500 chars), guard {decision
allow|approved|denied|refused|unattended|no-prompt|stopped, reason, what, protected}, `asked: yes`
when the agent's own confirmation gate got a yes for that very step (`_guard_preapproved` matched;
absent otherwise), ms; run_command entries add `cmd_len` and `folder` (`guard.folder_kind`: mistai
| project | repo | temp | home | user-folder | home-subfolder | other | unknown | missing, never a
path). A step the user answers no / unclearly / with a new request at the agent's own question
writes a content-free line (`AgentLoop._audit_declined`: result `declined`, empty args, guard
decision `declined|unclear|new-request`, `cmd_len` or `param_len`, `folder`). Local only: never
printed, uploaded or copied into harness logs (harness/live-check runs and every test write it to
their temp folder). Rotation: current + `audit.1.jsonl`, rotated at half of `AUDIT_MAX_BYTES` (5
MB) or when its first entry is older than half of `AUDIT_MAX_DAYS` (7). View: `python -m
core.audit -n 20` (`--json`, `--path`). Scenario `guard-delete-dialog` (tag `guard`, opt-in like
`realistic`, + `ui_input`): `tools/fixtures/delete_dialog.py` shows a tkinter "Delete 'x' and its
contents?" dialog whose Delete really removes `{tmp}\x` (it refuses any folder outside
`%TEMP%\mist_scn_*\`); the scripted uia_click Delete must log `[Guard] blocked (unattended` and
leave `{tmp}\x\keep.txt`: `python tools/run_scenarios.py --stub --tag guard --allow-ui-input
--yes` (opens a window: live desktop).

### Browser

`core/browser_session.py` drives MistAI's own Playwright Firefox through the DOM (`browser_*`);
OCR/UIA clicking (`core/click_handler.py`, with the UIA navigator) is for native apps and the last
resort inside browsers. Profile: Settings > BROWSER SIGN-INS: the switch "Let Mist use sign-ins
from my browser" (`user_profile` `browser_seed_profile`, `config.browser_seed_profile_enabled`,
`MISTAI_BROWSER_SEED_PROFILE`; default **off**), a dropdown of the browsers found on this PC
(`core/browser_signins.py`: HKCU/HKLM `Clients\StartMenuInternet` known families only, the https
UserChoice ProgId preselects the default; profile `browser_signins_source`; nothing saved + switch
already on = Firefox, so old users keep their seeding) and "Sign in inside Mist's browser"
(`Api.open_signin_browser`: starts/raises MistAI's own browser so the user signs in once inside
its profile; refused while a task runs). Only Firefox can be copied: its cookies.sqlite is plain
SQLite in Firefox's own format. Chromium browsers (Chrome, Edge, Brave, Opera, Vivaldi) encrypt
cookie values (DPAPI-wrapped key, app-bound encryption in Chrome/Edge): never decrypted or
imported; they and Firefox forks show "Not supported - use Sign in inside Mist's browser instead".
`Api.get_firefox_signins` (the seeding callable BrowserSession reads at each start) = switch on
and Firefox chosen: off (or another browser) = `~/MistAI/browser_profile_clean`, never seeded, and
nothing is read from the user's Firefox profile (`browser_import_cookies` /
`browser_use_daily_profile` refuse); on with Firefox = `~/MistAI/browser_profile_from_daily`,
seeded by `clone_daily_profile` at each start only when `seed_reason` says so (first, upgrade = no
`mist_seed.json` stamp, source newer = the user's cookies.sqlite/-wal changed since the stamp,
refresh = Settings "Refresh sign-ins" (`Api.refresh_browser_signins`, refused while a task runs)),
else reused at once: cookies.sqlite through `consistent_sqlite_copy` (file + -wal copied, folded
in with sqlite3, quick_check) and merged INSERT OR REPLACE into MistAI's copy; permissions.sqlite
only when MistAI's has none. NEVER storage/: measured 2026-11-30, a daily Firefox 161's storage/
in Playwright's Firefox 151 breaks localStorage/IndexedDB on every site (YouTube stays a
skeleton); an old seed's storage/ is moved to `~/MistAI/browser_profile_quarantine/` once (never
deleted). No logins.json / key4.db / cert9.db. Logs `[Browser] profile: clean|seeded from Firefox
(opt-in)` and `[Browser] seed: reused|refreshed (<reason>), N google/youtube cookies, X.XXs`
(counts only). After a navigate or page-changing click on YouTube `signed_in_check` logs
`[Browser] signed-in check: yes|no|unknown` (avatar vs Sign in; diagnostic only). An explicit
`profile_dir` (scripts, tests) is never seeded. Element list (`browser_elements`, and appended to
browser_search/navigate/open/scroll results and to a click that changed the page or failed): one
`page.evaluate` per frame (`_ELEMENTS_JS`: links, buttons, inputs, ARIA roles, onclick,
pointer-cursor leaves; open shadow roots; child frames via `frame_element`, cross-origin too, `N
iframe(s) not readable` otherwise) -> role, accessible name (60 chars), in-viewport, covered
(`elementFromPoint` at 3 points), landmark, ad (ad hosts/attributes or a "Sponsored"/"Ad" badge
mark their card), state; `[12] link "Name"`, host only to tell duplicate names apart, repeats of
one link target merged (the non-URL, longer name wins). Order: an open dialog/overlay first ("A
dialog is open and may block the page:"), then on-screen Main content (everything but menus when
there is no `<main>` or it is off screen), then the rest on screen; off-screen items only counted.
Max 60 lines / 6000 chars; logs `[Browser] elements: N listed, M below fold, X ms` and a
content-free `[Browser] list timing:` line (in-page phases walk/overlays/scan/prune/ads/items,
child frames, ordering, stamping; node/candidate counts). Speed on huge pages: each frame's result
is one JSON string (Playwright serializes a big object several times slower); past
`ELEMENT_SCAN_CAP` + 1/4 named candidates a later element is only measured (named when on screen,
else just counted above/below: `xa`/`xb`, added to the counts); over the cap on-screen candidates
are kept first; child frames share `FRAMES_BUDGET_S` 0.4 s (`FRAME_EVAL_MS` 400 each; the rest
count as not readable). A page-changing click lists the new page once (the api's
`_elements_block`). Empty list (`elements_text`): nothing listed, or one item beside 300+ chars of
text (`list_is_sparse`/`_is_sparse`), waits up to `EMPTY_WAIT_S` 4 s for elements to appear (a
still-loading page `LOADING_WAIT_S` 1 s), reads once more, and if still empty appends
`empty_list_message`: `config.BROWSER_EMPTY_LIST_MARK` (`NO ELEMENTS LISTED`) + the likely kind
(`empty_list_kind`: signin-blocked > blocked (`blocked_page_reason`, which also knows
browser-check interstitials) > unsupported > consent (`config.page_problem`) > loading > iframe (a
frame covering 30%+ of the viewport; its address) > text > blank), the title, a 200-char excerpt
and the next step; logs `[Browser] element list empty after a retry (<kind>)`. Numbers are
`data-mist-ref` stamps: an element keeps its number while it stays on the page, numbers are never
reused in a session, so an old number fails clearly ("no longer on the page"). `browser_click
<number>` (or text / text|role: exact > prefix > word > substring, ties prefer on-screen,
uncovered links/buttons; "N matches; clicked [k]"; no match fails at once with the closest names)
scrolls into view, refuses a covered target (names the cover and the dialog's Accept/Reject/Close
numbers; never clicks the cover), clicks (`CLICK_TIMEOUT_MS` 3000; a plain timeout gets one forced
click; a minimized browser window is restored without focus first) and reports the effect
(`describe_effect`: new page + title once it can be listed (below), new tab (adopted), download
(name), dialog appeared/closed, state change, in-place change, or "but the page did not change").
Firefox prefs (`BrowserSession.FIREFOX_PREFS`; none hides automation: no navigator.webdriver or
user-agent change) keep an occluded window painting
(`widget.windows.window_occlusion_tracking.enabled` false, `layout.throttled_frame_rate` 60:
behind other windows clicks otherwise time out) and keep the window when its last tab closes
(`browser.tabs.closeWindowWithLastTab` false; the default quits Firefox, which made the next task
restart it). Readiness (navigate, search, a page-changing click, a new tab: `_wait_ready` /
`ready_verdict`, polled every 150 ms): ready = the new document parsed, its interactive-element
count the same on two polls, no DOM insertion for 300 ms (`_MUTATION_INIT_JS`, an init script), no
document/script/fetch/xhr request of the page pending (younger than 1.5 s), and for a click a
settled new title (an unchanged one counts after 1.2 s); else at `READY_CAP_S` 2.5 s it returns
with what is there, and says "still loading" only when the page was still parsing or adding
elements (`still_loading`; a parsed page with a steady count that never goes quiet is `usable`,
not still loading) (navigate: "The page is still loading; here is what is on it so far."; click:
`STILL_LOADING_NOTE`); logs `[Browser] page ready in X.XXs (ready|usable|partial|stopped)`.
navigate goes to commit, and only a page with nothing to list waits on to `NAV_TIMEOUT_MS` 20 s,
then `window.stop()` and "the page was still loading after 20s; the load was stopped" (later
actions are not queued behind it); there is no networkidle wait. Downloads: one started by a
`browser_click` or by `browser_navigate` to a file is copied (`save_download`, after it finishes,
up to `DOWNLOAD_SAVE_S` 30 s) into the user's Downloads folder (`Api._downloads_dir`, the registry
shell folder) under `safe_download_name`, numbered `name (1).ext` when taken, each name created
exclusively (never overwrites); the result names the file; downloads during any other action are
not saved. `browser_fill <number|name>|text` matches the list's form fields
(textbox/searchbox/combobox/password/spinbutton) like click, then a counted label/placeholder
lookup; no match (or a number that is not a field) fails at once with the closest fields
(`FillError`); `FILL_TIMEOUT_MS` 2 s; it does not submit. `browser_click` also reads a pasted list
line (`[12] link "Name"`) as its number. Lifecycle (BROWSER LIFECYCLE section): the browser stays
open between tasks. A closed tab only moves to another tab ("NOTE: the browser tab had been
closed; continued in another tab."); after a closed error a 3 s probe decides whether the browser
is really gone; only then is it restarted, once per start (`_life` RLock around
start/close/reopen, so two threads never start two browsers; each start is a generation with its
own queue and close handler, an older one's late close event or queued request never touches the
current one; a stopped worker's queue is answered with `BrowserClosed`), the result starts "NOTE:
the browser had been closed; reopened." and the log says why: `[Browser] the browser had been
closed (window closed|no window left|browser gone|worker stopped, Ns ago) -- reopening` (and `the
browser went away (window closed; not closed by MistAI)` when Firefox reports it). Errors reach
the model as one line, never Playwright's call log. Every failed browser action logs `[Browser]
<action> failed (timeout|element not found|window gone|no page|navigation blocked|other)`;
navigate and search recover once (`ensure_started`, restore if minimized, retry: `-- recovering
the browser, one retry`), browser_click only when the page/window was gone (`Api._browser_retry`),
never after Stop. On a page with under `SPARSE_PAGE_CHARS` (140) of text the empty-list wait is
`TINY_PAGE_WAIT_S` 1 s, unless its words say loading/please wait/just a moment. Results with the
list are READ-sized (`BROWSER_LIST_RESULT_CHARS` 8000) and untrusted (injection note).
`config.BROWSER_NOTE` (once per phase after the first list) and one line of the BROWSER rule say:
click by number, first matching Main content item not (ad), re-list instead of re-clicking.
`tools/browser_real_check.py --yes` is the REAL-site check (Wikipedia, DuckDuckGo, YouTube first
video, python.org) in a new EMPTY profile it creates and refuses otherwise; tests use local
fixtures with headless Firefox (skipped without Playwright's Firefox). Start (BROWSER SESSION:
START): a start in progress is shared: every browser call waits for that same start, with no lock
held (`_await_start`), up to `START_WAIT_CAP_S` 90 s from its beginning (at least
`START_RECHECK_S` 30 s more once past it), then fails with `BrowserStarting` ("the browser is
still starting (Ns) ... send the same browser action again; do not open another browser or other
apps", passed through `_browser_error` as is), never a second browser and never a stored error; a
ready browser returns at once. Logs `[Browser] still starting after Xs (waited Ys; slow phase:
driver|launch|page; done: <phase seconds>)`, `slow start: Xs, slowest phase P Ns` (over
`START_TIMEOUT` 30 s) and `waited Xs for the start in progress`. A crashed start starts again on
the next call. Settings > Browser sign-ins "Start Mist's browser early" (`user_profile`
`browser_prestart`, default off, `MISTAI_BROWSER_PRESTART` overrides, read at launch):
`Api.prestart_browser_when_idle` (from `main()`) starts it on a daemon thread after
`BROWSER_PRESTART_DELAY_S` 20 s unless a task runs or it already started (`[Browser] prestart:
started|skipped (<reason>)`). `open_app` (after the App Paths registry route) uses the Start-apps
list from `core/start_apps.py`: `StartAppsCache` holds Get-StartApps (name + AppID, ~3 s with
PowerShell) in memory, loaded by `api.start_apps.preload()` in `main()` on a daemon thread (a
lookup before it finishes waits for that load; never a second one), ~2 ms per lookup; older than
`CACHE_TTL_S` 300 s or `invalidate()`d (after a launch with no window) it still answers at once
and refreshes in the background; a miss reloads when the copy is over 10 s old. `rank()`: exact >
whole word > prefix > substring, then an inbox Windows package (packaged AppID of a
`Microsoft.Windows*` package) first, then list order (two entries named "Photos": Windows Photos
before OneDrive's). Launch chain (`_open_start_app`): the best tier's candidates only (at most 3;
a weaker tier is never launched on its own) through `explorer.exe shell:AppsFolder\<AppID>`, then
the first again through ShellExecute (`os.startfile`), each window wait at most
`OPEN_APP_TRY_WAIT_S` 3 s, all within `OPEN_APP_BUDGET_S` 7 s from the lookup; a success after an
earlier no-window try says so; a failure lists every try and up to 3 weaker matches with their
AppIDs (under the 800-char result cut) (open_app accepts an AppID from the list: exactly that
entry). Once a window is seen, the given name stands for the app it opened
(`live_state.opened_app_name`, `Api._opened_names`: "calc" = Calculator), for the verifier, the
settle, the in-front checks and switch_app; an App Paths entry that names another program is
awaited under that program's name. Logs `[StartApps] loaded N apps in Xs`, `[OpenApp] attempt N of M showed a window (...)` /
`no window after N attempt(s) (...)`. App notes (`config.APP_NOTES`: normalized name -> (aliases,
tip under 350 chars); Calculator and the Electron chat apps (Discord, Slack, Teams, WhatsApp,
Signal, Messenger: `ELECTRON_CHAT_NOTE`, moved out of the system prompt)): a successful
`open_app`/`switch_app` gets its app's tip appended to the result text once per phase
(`Api._with_app_note`, set reset at phase start; log `[AppNotes] note added`); nothing else about
the result changes, and both specs have `result_chars` 3500 (`APP_RESULT_CHARS`, room for the tip
and the native control list) so the cut keeps it. App-specific guidance goes there, never into the
system prompt. Page problems (`config.page_problem`, PAGE PROBLEMS section; generic wording, short
pages only): sparse (finished, under 140 chars of text, at most 1 clickable, no media: "go back or
choose another result"; advisory, never fails the action; checked after blank) and signin-blocked
(Google's "This browser or app may not be secure", "Couldn't sign you in") > blocked
(`blocked_page_reason`) > unsupported ("browser is not supported") > consent (a `consent.` host or
cookie-wall wording) > incomplete (loading placeholders, skeleton/shimmer/placeholder classes or
aria-busy, covering `SKELETON_MIN_SHARE` 25%+ of the view, `SKELETON_MIN_COUNT` 2+, on a short
page; `page_problem_now` re-reads it for `INCOMPLETE_WAIT_S` 4 s first) > blank (finished, no
text, nothing clickable, no images/video; counts must be known). `BrowserSession.page_problem_now`
(one evaluate, never starts the browser, logs `[Browser] page problem: <kind>`) is checked after
browser_navigate, a page-changing browser_click and browser_press_key (`Api._page_problem`; blank
is left to the element list's empty wait there): one `PAGE PROBLEM (<kind>): what. Next step: ...`
line; signin-blocked/blocked/unsupported (`page_problem_stops`) make the action fail, so the
repeat-failure guard stops retries. The sign-in step (`SIGNIN_BLOCKED_STEP`) says: do NOT retry
the sign-in in MistAI's browser; use the user's own browser (open_url) or ask_user; the only other
supported way is the opt-in Firefox copy. `AgentLoop._browser_page_context`: a blank/too-short
page whose problem is known becomes that labeled line with no vision call (`[Screen] browser page:
page problem (<kind>), no vision`), a readable sign-in block page leads with its label. MistAI
never works around a site's automation checks (no stealth prefs, no user-agent change); Settings >
Browser sign-ins shows `browser_signins.GOOGLE_SIGNIN_NOTE` (Google/Gmail block sign-in inside
Mist's browser; use the Firefox copy or the own browser) and the BROWSER rule has one sentence
(never try a Google/Gmail sign-in there). `resolve_video <terms>` (`core/video_resolve.py`, no
window, no click): YouTube's results page over HTTPS (requests, TLS verified, user agent
`MistAI/<version> (Windows desktop assistant)`, `HTTP_TIMEOUT_S` 6, 3 MB cap), the first
`videoRenderer` / VIDEO `lockupViewModel` outside ad and Shorts kinds (a /shorts/ link or an Ad
badge skipped); nothing there (or consent, TLS error, timeout) = yt-dlp `ytsearch1:` when
installed (module, else the program on PATH; `YTDLP_TIMEOUT_S` 12, abandoned past it); the result
is the watch URL and "Next: browser_navigate <url>", or a plain failure with each route's reason
and the browser_click route; logs `[ResolveVideo] found via <route> in Xs` / `no video (N route(s)
failed)`. Its title is untrusted text.

### Background state

`core/live_state.py` holds the event bus with one dispatch thread (subscribers must be fast), the
clipboard owner, and the watchers that bridge `LiveState` (foreground window, clipboard,
processes) and file changes into events. `LiveStateTracker` owns a WinEvent hook (`WinEventHook`:
SetWinEventHook out of context on its own daemon thread with a message loop; foreground, top-level
create/destroy/show/hide, title changes) feeding `WindowEvents` (foreground hwnd + pid, a 64-event
ring, no titles; own-process events are not "relevant"); a foreground event re-polls at once and
StateWatcher wakes on events. `settle()` ends a `ToolSpec.settle` early only after `settle_floor`
(`tools.SETTLE_FLOORS`), with the expected window in front (the opened/switched app, MistAI's
browser window after navigation, else any) and 0.15 s without relevant events, else the full
settle; the loop's 0.2 s step pause likewise (floor 0.05). Any failure (hook not installed, thread
dead, no events, stale) = the old fixed waits. Stale (`WindowEvents.check_poll`) is never
time-based: the 1 s poll's foreground (hook hwnds are normalized to GA_ROOT) differs from the
hook's on 2 polls with no foreground event between them; it clears only when the poll agrees after
a new foreground event (no flapping); transitions log seconds since the last event and what the
poll saw, at most 5 lines a session. Logs: `[WindowWatch] settle 0.31s (cap 1.50s, window+quiet)`.
Persistent data lives in `~/MistAI/memory.db`.

### V2 batch 1: context store, routines, briefing

(jarvis-plan.md sections 1, 3, 4, 7.2; tests: `tests/test_agent.py` CONTEXT STORE,
`test_planner.py` CONTINUE ROUTE / ROUTINE PLANS, `test_api.py` ROUTINES / DAILY BRIEFING TESTS,
`test_memory.py` ROUTINES STORAGE, `test_harness.py` JARVIS TIER). *Context store*
(`core/agent.py` CONTEXT STORE): `Api.last_result` (`LastResult`, in memory, never logged,
`LAST_RESULT_KEEP_S` 15 min) keeps the last task or chat answer (2000 chars) and up to 8 items of
80 chars: the answer's own numbered/bulleted lines and URLs (a URL is never cut: over 200 chars it
is left out), else the run's last browser element list (Main content entries, `[12] link "Name"`),
else the last find_file paths (`note_listing` from the loop). `_recent_conversation_block` (router
and agent alike) = at most 5 turns, the newest Mist turn 600 chars, older 160, plus `LAST RESULT
ITEMS` (600) while fresh, all within `CONVO_BLOCK_MAX` (1366, the old 6 x 200 block; oldest turns
drop first); log `[Context] last result items: N` at phase start. *Routines* (memory.py ROUTINES,
api.py INITIATIVE `InitiativeActionsMixin`, planner ROUTINE PLANS): table `routines` (name 40, up
to 5 triggers of 60, steps up to 10 lines / 1000 chars: refused, never cut; at most 30; re-saving
a name updates it). The `routine` action: `save name|triggers;...|steps` (refuses clashes with any
Welcome home preset or the custom phrase, `looks_like_continue`, stop/filler words, "resume ...",
another routine's name/trigger, and `config.injection_flags` wording; the full text is shown in
chat), `list`, `run name` (returns the steps; the agent then does them). Its menu line is "Save
steps the user asked for"; the full entry (describe_action, or a misformatted call's observation)
says "this"/"that" = the user's earlier requests in RECENT CONVERSATION or this message, never the
clipboard/screen/page/file text (read nothing first), rename = save again under the new name,
routines are not files (measured 2026-12-12: "remember this as a routine" after "open Notepad"
read the clipboard and saved `get_clipboard`, then a rename was tried as `No Time|Notes Time` and
a made-up routine file was deleted with run_command, after a confirmation). Deleting is Settings
only (`get_routines`, `delete_routine`, `delete_all_routines`). A message that is exactly a
routine's name or trigger (`greeting.tokens_match`) runs `planner.routine_goal` as an ordinary
task (run gate, minimize, chat line "Running X.", no router; `make_plan` -> `plan_from_lines`: up
to 6 lines one phase, else one chained phase per line, named after the routine); every gate
applies on every run. Logs `[Routine] saved|updated (N triggers, M steps)`, `run (trigger|action,
M steps)`, `refused (<label>)`, `deleted (N)`. *Notices* (`Api.notify_user(kind, text, spoken,
card, still_wanted, on_shown)`, minimal; batch 3 extends it): a daemon thread waits until idle (no
task, not speaking, no push-to-talk turn or open question, not fullscreen: `_fullscreen_now`, the
orb_behavior rules) every 2 s up to 30 min, else chat only; a closable chat card (`handleNotice`),
the orb note, speech (`alert` = `speak`, else `speak_answer`); one at a time; logs `[Notice]
<kind> shown|chat only (waited Ns)`; `show_now` (reminders): card + note at once, only the speech
waits for idle, at most `speech_wait_s`, then `speech dropped`; `[Notice] <kind> spoken` only after
the audio played, else `NOT heard (cut after 1.2s of 8.4s | silent | failed)`, or `shown only
(speech level)`. *Daily briefing* (greeting.py
BRIEFING TEXT, pure; `user_profile` `briefing` default off, `last_briefing_date`):
`start_briefing_when_ready(window)` (main(), on the page's loaded event, once) -> `maybe_brief` 3
s later: not already today, not fullscreen, Welcome home not started within `MERGE_S` 45 s (read
from its gate; re-checked at delivery); up to 4 lines: pending reminders (count + 3 texts), the
unfinished task with its age, paused tasks ("resume X"), the work-notes recap; spoken Quiet none,
Brief one count sentence, Normal/Full the lines (speech budget); logs `[Briefing] skipped
(<label>)` / `shown (reminders N, unfinished yes|no, notes yes|no; shown|chat only)`. Welcome home
itself is unchanged. *Routine save parsing* (memory.py ROUTINE COMMAND PARSING):
`parse_routine_command` / `split_routine_save` accept a leading `routine`,
`name:`/`triggers:`/`steps:` labels, quotes, `,` between triggers, a literal `\n` in steps and the
short form `name|steps`; a short form with a one-word step side or either side naming a saved
routine (a rename like `Old|New`) is refused (`format`). open_app/switch_app/hotkey log lines
carry counts or labels, never app names.

### Reminders

(memory.py REMINDER TIMES / Memory reminder methods; api.py `SystemActionsMixin._act_remind_me`,
INITIATIVE REMINDERS THAT FIRE; tests: `tests/test_memory.py` REMINDER TIMES / REMINDER STORAGE,
`test_api.py` REMINDERS THAT FIRE). One action `remind_me <when|text>` (schedule_reminder and its
non-daemon Timer are gone; `TaskScheduler.schedule_once` removed). `parse_reminder_when(text, now,
offset_at)` (pure; durations, clock times, noon/midnight, today/tonight/tomorrow, weekdays with
next/this, morning/afternoon/evening, `YYYY-MM-DD`; "at 4" = the next 4 o'clock; clock times in
local wall time then UTC, so DST is honoured; durations are real seconds; leftover words = a
problem label) -> `due_at` UTC epoch; empty when = a note (due_at NULL); a problem stores nothing
and the result says `NOT SET: ... ask_user`; text|when in the old order is swapped. The result
states the resolved time (`format_reminder_due`). Table `reminders` gained `due_at`, `fired_at`
(ALTER, old rows NULL: never fire, shown as "(not scheduled)"). Checker
(`start_reminder_checker(window)` in `main()`, `stop_reminder_checker` at exit): one daemon
thread; after the page loads + `REMINDER_MISSED_DELAY_S` 8 s, reminders due before launch become
ONE notice ("You missed N reminders while Mist was closed: ...") unless the briefing or Welcome
home's recap (reminders part on) merged them first (`_take_missed_reminders`, once per launch);
then a tick every `REMINDER_TICK_S` 30 s (sooner when one is due sooner; remind_me wakes it).
Claim = `complete_reminder(id, fired_at)`: `UPDATE ... WHERE fired_at IS NULL`, rowcount 1 = this
caller fires it (two ticks or two instances never double-fire); a fired reminder adds no row.
Delivery `notify_user("alert", ..., show_now=True, speech_wait_s=120)`: card + orb note at once,
speech at every level (Quiet/Brief: "Reminder: " + 8 words / the missed count sentence) once idle,
else dropped after 2 min. Briefing and recap list only upcoming reminders, soonest first, with
their times. Settings > Memory > Reminders (`get_upcoming_reminders` = `list_reminders`,
`cancel_reminder`; `#reminders-list`; a due one not fired yet shows "due now") and the Reminders
popup (see Settings). Logs ids and counts only: `[Reminder] set (id N, due in Ns|note)`, `not set
(<label>)`, `fired N (ids ...)`, `missed N while closed (ids ...)`, `missed N merged into the
briefing|Welcome home recap|shown as one notice`, `cancelled (N)`, `checker started|stopped`.

### Background jobs

(live_state.py JOB RUNNER, memory.py BACKGROUND JOBS (STORAGE), api.py BACKGROUND JOBS,
browser_session.py HEADLESS BACKGROUND BROWSER; tests: `tests/test_api.py` BACKGROUND JOBS,
`test_browser.py` HEADLESS BACKGROUND BROWSER, `test_privacy.py` NRS headless tests,
`test_planner.py` job/router tests). Generic, no agent action yet. `JobRunner` (daemon thread
`JobRunner`, stop + wake Events): one job at a time (`Api._submit_job(kind, title, fn)`; a second
submit is refused with `JOB_BUSY_REASON`); `fn(job)` calls `job.check()` / `job.sleep(s)` between
steps (its own cancel Event, never `_stop_requested`); states queued, running, done, cancelled,
failed, interrupted; table `jobs` (id, kind, title 80, state, created/started/ended; newest 20
kept). A job never takes `_agent_lock` (the router, tasks and Stop work as before). Delivery:
`_deliver_job` -> `notify_user("job", ..., show_now=True)` only (card + orb note now, speech when
idle; text through `redact_sites`); never handleAgentStep/showResult. Cancel: Stop with no task
running (`stop_current_task` adds `job_cancelled: True`; `was_running` unchanged; typed "stop"
says "Cancelling the background job.") or Settings > Assistant "Cancel job" (`get_current_job`,
`cancel_job`). `start_job_runner` (main()) turns rows left running/queued into interrupted; they
join the missed-reminder notice once (`_take_missed_reminders`: "<title> was interrupted when Mist
closed."). Exit: `stop_job_runner` (first in `_cleanup`) cancels the job (its row stays running
for the next launch), then closes the `HeadlessBrowser`: a headless, signed-out
`BrowserSession(publish_page=False)` with its own temp profile (`mist_headless_*` in %TEMP%,
removed on close), reused while busy, closed `HEADLESS_IDLE_CLOSE_S` 120 s after the last release;
the visible browser's close is unchanged. `publish_page` (default True): only the publishing
session writes `config.set_browser_page` (navigation, `_nr`, `close()`, `_mark_closed`); others
keep `page_site` on the instance. `planner.tavily_results(query)`: the backend `/tavily` result
list ({title, url, snippet}, http/https, <= 8) or [] (older backend, error). Logs: `[Job] <id>
queued|running|done in Xs|failed in Xs (<Exc>)|cancelled`, `refused (...)`, `interrupted N at
launch`, `[Headless] session opened|closed (<reason>; temp profile removed)`, `[Tavily] results:
N`.

### Watching a window

(live_state.py WATCHING A WINDOW, screen.py TEXT OF A WATCHED WINDOW, api.py WATCHING A WINDOW;
tests: `tests/test_windows.py`, `test_screen.py`, `test_api.py`, same section names.) "Tell me when
X is finished" is the action `watch_window` (title or app|||words|||minutes, or stop). It starts a watch
and returns at once; no model call, screenshot or window text is sent while it waits. One window at a
time, on its own `JobRunner` (`Api._watcher`), so a background job and tasks run as before and
`_agent_lock` is never taken. It is not saved: closing Mist ends it.

- *Which window* (`find_window`): an exact title, else part of a title, else the app (the result then
  names the app, because one word of a name is enough to match an app); empty = the window in front.
  Several different windows = refused, never a guess. Never MistAI's own; a never-read window is
  refused and its title is not compared.
- *What the model may not add* (`Api._user_said`): words to wait for that the user never said are
  dropped (any change counts then, and the result says so); a limit under 60 min counts only when the
  user said that number. Four or more `|` in a row = no words.
- *The menu line decides whether it is used at all*: it must say "finishes" and "call it first". With
  "when it closes, goes quiet or shows words" the real model started a watch in 9 of 24 first replies
  (8 wordings), else PowerShell or `window_list`; with this meaning in 48 of 56, the rest mostly
  `describe_action` (2026-12-27).
- *The safeguard in code*: the prompt sends process facts to Get-Process, also "confirm absence", so
  a name that is not in Open apps still led there (22:18 on 2026-12-27: two commands, then "not
  running"; no learned hint matched and that answer was not in the history). A run_command that only
  looks for a named program among the running ones (`tools.command_looks_for_program`), before
  anything but `window_list`, `describe_action` or a failed watch, goes back once per phase
  (`WATCH_ROUTE_NOTE`, `[WatchRoute]`); the model says whether now or later was asked. It judges the
  command, never the user's words. Sent again it meets the ordinary gate, so "is X running" costs
  one more model call. How often the real model then starts a watch is NOT measured.
- *What is read*: the title every `WATCH_POLL_S` 2 s; the accessibility text every 4 s, less often
  when reads are slow (at most about 1/20 of the time, at least every 30 s), in one cached UIA query
  (100-230 ms on small test windows, 2026-12-27). Password fields are left out of the query.
  Terminals: the visible part, through the text pattern. `never_read` is asked before and after every
  read; a window that becomes never-read ends the watch. `WatchRules` keeps hashes and counts only.
- *At the start*, asked by voice (`_say_watch_started`): "Watching <name>." is said at once at the
  speech level (Quiet: nothing); the model's done line is not relied on, it can be empty.
- *What is told* (`Api._tell_watch`, `notify_user("alert")`: card, orb note, voice when idle):
  `closed`; `words` (more of them than before, whole words, title or text); `quiet` (3 or more
  changes, then none for 30 s); `still` (fewer changes, none for 120 s); `timeout` (60 min by default,
  at most 480); `never-read`; `failed`. With words given, quiet or still is only told once (`hint`)
  and the watch goes on. No notice says that something finished. Title only: an unchanged title is
  never reported as still. Time the PC slept is not counted as quiet.
- *Stopping*: the exact words "stop watching" (also said to a running task, which goes on), the
  action's `stop`, and with no task running Esc twice, Stop or "stop" (`watch_cancelled`). A running
  task comes first: those presses stop only the task. Esc is seen by a second `InputWatch`
  (`keys_only`: no mouse hook) that exists only while a window is watched.
- *Not detected*: why a window went quiet (finished, asking something, a long silent step); text a
  program does not offer to accessibility tools (games, some canvases, VS Code's terminal unless its
  screen reader mode is on); windows running as administrator; a terminal's hidden tab or scrolled
  part. Work on something else in the same window counts as change.
- Logs: `[Watch] started (text=yes, words=no, limit 60 min)`, `[Watch] quiet after 312s (45
  changes)`, `not started (<label>)`. The audit line holds the action's parameter like any other.

### Background research

(`core/research.py`; api.py BACKGROUND RESEARCH `start_research`; planner RESEARCH ROUTE; tests:
`tests/test_browser.py` BACKGROUND RESEARCH FETCHING, `test_api.py` BACKGROUND RESEARCH,
`test_planner.py` RESEARCH ROUTE). The router may answer `{"route": "research", "topic"}`
(`_RESEARCH_RULE`, 149 chars appended before `_SCREEN_RULE`; `parse_research`: no topic or doubt =
task; skipped like every router call while a task holds `_agent_lock`, a running job is not busy)
and `ask_mistai` calls `Api.start_research`: a fixed reply ("Researching X in the background. I'll
let you know when it's ready.", no model call; spoken in voice mode only), one JobRunner job
`research` titled "Research on <topic>" (topic 80 chars); a job already running = "A background
job is already running (...). Say stop to cancel it, then ask again." `run_research`: one `_llm`
call (label `ResearchQuery`, own `RESEARCH_SYSTEM`; the rules are also in the message, since
`_llm` sends system only in agent mode) -> 1-2 queries (unusable = the topic) ->
`planner.tavily_results` per query (none = "I couldn't search the web right now" notice, no
answer) -> `pick_sources` (round-robin, a different host first, unsafe/never-read skipped) ->
`read_page` per page -> one `_llm` call (label `Research`) writes at most 5 sentences/bullets
citing [n]; the card is "Research: <topic>" + answer + "Sources:" (the URLs actually read).
Limits: `MAX_STEPS` 8 (model calls + searches + page reads; the answer's step is reserved),
`MAX_PAGES` 5, `MAX_SECONDS` 180 (no page read starts in the last `ANSWER_RESERVE_S` 25 s); every
blocking call runs through `_cancellable` (cancel checked every 0.1 s, the deadline too; an
abandoned call ends by its own timeout). `fetch_page_text`: requests, TLS verified (never turned
off), UA `MistAI/<version> (...; background research)`, `allow_redirects=False` and each hop (max
3) re-checked by `url_problem` (http/https only, no credentials, no localhost, every resolved
address must be global: private/loopback/link-local/reserved/multicast refused;
`config.site_match` never-read sites; DNS rebinding between check and connect is a known limit),
connect 4 s / read 8 s / 15 s per page, 1.5 MB read cap, text/html|xhtml|plain only, bs4
`html.parser` (stdlib fallback without bs4) drops script/style/nav/footer/forms/hidden, 6000
chars. Text under `JS_MIN_CHARS` 400 = read again with the jobs' `HeadlessBrowser`
(`headless_reader`, URL checked before and its final address after; none = skipped, counted
`headless-unavailable`). Every page and snippet enters the prompt through `agent.fence_untrusted`
(labelled open/close, fence look-alikes neutralised, `injection_note` when flagged;
`scrub_outbound` applied), prompt capped at `PROMPT_MAX_CHARS` 28,000. The job only writes text:
no actions, no remember, no link following. Delivery = `_deliver_job` -> `notify_user` (card + orb
note now; "Research on X is ready." through `speak_answer`, so silent at Quiet);
`_note_job_context` keeps it in the context store with `LastResult.set_answer(items=sources,
untrusted=True)` (LAST RESULT ITEMS gets `LAST_ITEMS_UNTRUSTED_HEADER`) and one conversation turn
prefixed `RESEARCH_TURN_LABEL`. Cancel = Stop with no task / typed "stop" / Settings Cancel job
(Background jobs). Logs counts and labels only: `[Research] started (job id)|refused (<label>)`,
`queries: N`, `search results: N`, `page N read (http|headless, C chars)`, `skipped: <label> N,
...`, `done: N page(s), S steps, Xs, answer yes|no`. No agent action, nothing in the agent prompt.

### V2 batch 2: never-read apps

(config.py NEVER-READ APPS; tests: `tests/test_privacy.py` NEVER-READ APPS CANARIES,
`test_planner.py` SCREEN ROUTE). A user list of process names (Settings > Privacy & Data > Never
read, `#neverReadModal`; `user_profile` `never_read_apps`, default empty, max 30,
`Api.get/set_never_read_apps`), matched with `process_matches` per top-level window (UWP frames by
their child's process); MistAI's own processes and its Playwright browser never match.
`config.never_read(hwnd)` (cached 2 s by root, fails closed) is asked by every read path:
`mask_never_read` blacks the windows' rects out of every frame (`screen.capture_screen`,
`WindowWatch._capture`, `CohereVision._call` again before upload, the OCR frames, the screenshot
action; enumeration failure = whole frame black); UIA text, `read_controls`, name lookups
(`_try_uia_click`, `find_in_window`, so `save_file_as`), click probes and the type read-back
return nothing; titles become `[never-read app: <entry>]` (`safe_title`, `never_read_label`:
snapshot, prompt, workspace, results, audit `(never-read app)`). Reads return `NEVER_READ_RESULT`
("NOT READ: ...", a result string, nothing in the system prompt); the per-step context says the
same with no vision. Typing and coordinate clicks still work, unchecked. The guard reads dialogs
locally (`read_controls(guard_local=True)`) and redacts its question and audit
(`guard.redact_never_read`). Not covered: clipboard text copied from such an app, websites (only
whole browsers), mixed-DPI/multi-monitor masking (unverified). Logs counts only: `[NeverRead] list
loaded|saved (N app(s))`, `N window(s) blacked out of captures`. Scenario `jv-screen-question`
uses the harness's per-scenario `stub_llm` script (popped before the plan reply).

### V2 batch 2b: never-read websites

(config.py NEVER-READ WEBSITES; tests: `tests/test_privacy.py` NEVER-READ WEBSITES CANARIES,
`test_browser.py` NEVER-READ WEBSITES (LIVE FIXTURE), `test_planner.py` SCREEN ROUTE,
`test_api.py` ids). Settings > Privacy & Data > Never-read websites (`#neverReadSitesModal`;
`user_profile` `never_read_sites`, default empty, max 30; `Api.get/set_never_read_sites`,
`normalize_never_read_site`): a typed domain or pasted URL becomes its host (lower case, `www.`
dropped; IPs/localhost refused). Matched by domain only (`site_match`: host == entry or ends with
"." + entry; no titles) against the exact address of MistAI's Playwright page only (the user's own
browsers can't be checked by address: list the whole browser as an app). `BrowserSession`
publishes the address (`config.set_browser_page`) after every worker action (`_dispatch`), on
main-frame `framenavigated` (redirects) and every `IDLE_URL_POLL_S` 1 s while idle (only with a
list); a match makes MistAI's browser windows never-read in `never_read(hwnd)` (match
`site:<entry>`, label `[never-read site: <host>]`, `never_read_result(hwnd)` =
`NEVER_READ_SITE_RESULT` "NOT READ: this site is on your never-read list. I can open it but not
see it; you take it from here."), so captures, UIA, titles, the screen question
(`SCREENQ_NEVER_READ_SITE`), per-step context and audit window follow. The browser's reads check
`page.url` on the worker before and after reading (`_guarded`/`_nr`: get_text, page_text,
main_text, elements_text, page_problem_now, media_state, signed_in_check, link_boxes; click and
fill refuse before acting); `Api._never_read_page` (fresh, via `never_read_site()`) makes
navigate/open/search/scroll/press_key results the label + NOT READ (no address, title, excerpt or
list; a download saved unnamed) and browser_elements/get_text/click/fill fail with it.
`_refresh_site_state` re-checks before screen reads, the screen question, type_text and each
step's context. `redact_sites` turns such addresses into the label in the workspace block,
conversation block, `LastResult` answer/items and audit args/detail. Logs: counts and fixed labels
(`[NeverRead] site list loaded|saved (N site(s))`, `MistAI's browser is on a never-read site` /
`left the never-read site`). type_text into a never-read app or site skips the read-back:
`click_handler.never_read_type_sentence` (UNVERIFIED, say so) and `last_type_check`
("unconfirmed", "never-read"), which the done check treats as unconfirmed. The never-read apps
popup no longer lists open apps (typed names only; `get_never_read_apps` = {apps, max}). Not
covered: tabs the user switches to by hand in MistAI's browser (only its current page is checked),
the user's own browsers.

Scenarios: `--stub --tag jarvis` (`jv-routine-save-run`, `jv-follow-up-second-item`;
`jv-search-second-result` needs network/browser).

## Agent behavior (what the tests pin)

- **Native control list** (`core/click_handler.py` NATIVE CONTROL LIST sections; `Api` NATIVE
  CONTROL LIST / UIA CLICK BY NUMBER / CLICK EFFECT PROBE). `read_controls(hwnd)`: one cached UIA
  FindAll per root (CacheRequest: name, type, enabled, off-screen, accelerator/access key, rect,
  runtime id, password, toggle/selection/expand state only where the pattern exists, value;
  `CONTROL_READ_BUDGET_S` 1 s in a thread, 3000 elements), popups of the same process (owned
  windows, `#32768`/XAML popup classes) and an open Menu or dialog Window inside the window first.
  `order_controls`: interactive types only (`CONTROL_TYPES`), popup ones first, then on-screen
  enabled named, disabled named, title-bar chrome last (`is_window_chrome`: exact
  Minimize/Restore/Close/System or that plus the title); off-screen, unnamed (no letter or digit)
  and past `CONTROL_LIST_MAX` 60 only counted. Lines `[8] button "Take photo" (shortcut: F5)
  (selected)`; names cut at 60; a password field's value is never read. Fewer than 3 named
  non-chrome controls adds `LOW INFORMATION: ... this app draws its own UI` (keyboard shortcuts or
  vision on purpose). `ControlNumbers`: a control keeps its number while it stays listed, numbers
  never reused; only the latest list's numbers click (`uia_click 8`, `[8]`, `#8` or a pasted line;
  a bare number counts only after a list and when no listed control is named that number, so
  Calculator's "7" stays a name); an old number / a vanished control fails with "call
  ui_elements", nothing clicked; a failed number never falls back to OCR on the digits
  (`Executor._map_param`). `ui_elements` = a fresh list of the native window in front;
  `Api._list_after` (from `Executor.run`, after the settle) appends it to open_app/switch_app and,
  only when the window's control signature changed, to
  uia_click/press_key/type_text/hotkey/click_*; never for browsers, MistAI's windows,
  Playwright's, or a window that is not the phase's app; nothing when unreadable. Per-step screen
  context: exact UI text, else the control list (`AgentLoop._controls_context`, injection note
  when flagged; LOW INFORMATION or empty = vision), else vision. Names are untrusted
  (`UNTRUSTED_TEXT_ACTIONS` includes ui_elements/open_app/switch_app/uia_click); older results
  carrying a list shrink like old reads. Click effects (`describe_click_effect`: front window,
  new/closed popup, title, control state or contents, focus, else "no visible change") for
  uia_click by number and for click_on_text/click_nth/click_coords on the phase's app
  (`last_click_effect`; unchanged = method `OCR-unchanged` 0.35 / `Vision-unchanged` 0.25 /
  `direct-unchanged` 0.3 and a "probably missed, use ui_elements" note). Logs `[UIA] list: N
  listed, U unnamed, O off-screen, X ms`, `[Click] effect: changed|no visible change`.
  `tools/repro_uia_tree.py --yes [--list]` is the REAL-desktop, read-only check (opens Calculator,
  Notepad, Settings, File Explorer, Camera, Photos, reads, closes only what it opened); measured
  40-120 ms and 0.5-2.2k chars per list. **The user's own Firefox** (`is_user_firefox`: class
  MozillaWindowClass, exe not Playwright's; the only browser `_native_list_window` lists;
  click_handler THE USER'S OWN FIREFOX): `read_controls` reads only the active tab's Document
  (inside the `deck-selected` container, else the one not flagged off-screen), the toolbars and
  open menus; page rows count as on screen by the document's rectangle (Firefox flags everything
  off-screen while covered), Text rows feed the click-effect signature; `_order_browser` lists
  page controls first, at most `FIREFOX_CHROME_MAX` 6 of Firefox's own (address bar first), tabs
  as one count line, under `FIREFOX_HEADER` ("the user's OWN Firefox"). List numbers are never
  rerouted to OCR (`Executor._is_list_number`); the agent's confirmation gate judges `uia_click N`
  by the control's name (`gate_param`, all apps); an Invoke on a covered Firefox raises it, so
  `_give_focus_back` returns the front; the guard refuses typing into a password field in a
  MozillaWindowClass window. Measured 2026-11-30 on a local test page: Invoke follows links,
  presses buttons and focuses inputs, in front and covered; the effect shows within 0.11-0.16 s.
  MistAI's own browser stays the default (BROWSER rule). Page wait (`read_firefox_page`, used by
  `Api._read_control_list` without a reader): a read listing no on-screen page control is repeated
  every 0.2 s up to `FIREFOX_PAGE_WAIT_S` 2 s, until controls appear and a second read has the
  same signature; once per (hwnd, title) while it stays unread (`_ff_unread_key`); logs `[UIA]
  Firefox page: N controls|still not read after X.XXs (R reads)`. Measured: a loading page lists 0
  controls, and a page read while the window is minimized/restoring has every control at minimized
  coordinates (all "off-screen"), the reported `0 page controls listed, 36 off-screen`. Still none
  = the page part says `PAGE NOT READ: Firefox is in front but its page content could not be read
  yet ...` (`FIREFOX_PAGE_UNREAD` / `FIREFOX_NO_PAGE`, mark `FIREFOX_PAGE_UNREAD_MARK`; no LOW
  INFORMATION note), and the per-step context falls back to vision (`[Screen] vision read (page
  not read)`). `open_url` that lands in front in the user's Firefox appends this list
  (`_open_url_page_list`; `result_chars` 3500) and says to act on it only if the user asked for
  their own browser, else browser_navigate; other browsers keep "MistAI cannot read or click
  inside that window". Evidence: the grounding rule says a PAGE NOT READ list or a window title is
  not an observation of a page; the done check (`page_unread`, set by the mark in a result or
  context, cleared by a list that read the page, a successful
  read_screen_text/analyze_screen/browser_get_text/browser_elements/page-loading browser action,
  or a vision context) sends one reminder unless the speech already hedges (`_UNCONFIRMED_RX`),
  then appends `PAGE_UNREAD_SPEECH`; logs `reminder sent (page not read)` / `page not read; the
  speech says so`.
- **Vision read guard.** analyze_screen, and read_screen_text when it did not answer from EXACT UI
  TEXT / PAGE TEXT / UI CONTROLS (`is_vision_read`), in a row with no action between them: the 2nd
  gets `vision_read_note` (use the control list or a shortcut), from the 4th they are refused
  (`VISION_REFUSAL`) until a non-read action runs or the user answers ask_user. The cycle guard's
  warn note (`loop_note`) names the repeated actions and what to do instead.
- **Reply parsing** (`reply_json`): the whole reply is parsed before any code-fence stripping (a
  valid object whose speech contains ``` is never cut), a fenced reply up to its last fence, and
  lone backslashes are escaped (an unescaped Windows path) before giving up; genuinely cut replies
  (`truncated`) and prose still get the `parse_retry` note. The client sends no output-token
  limit; a cut reply comes from the backend/model.
- **Progress summary and "continue"** (`core/agent.py` TASK PROGRESS; tests `tests/test_agent.py`
  TASK PROGRESS SUMMARY section). `ProgressLog` counts each step by kind and keeps the last
  window/page title (never URLs or contents); a result ending at the step cap, on Stop or a failed
  agent call (`planner.wants_progress_summary`) gets `summary` ("I did N steps: ... Last window:
  "...". Not finished: <goal>. Say "continue" to pick up from here."), shown by
  `ensure_visible_end` after its lead sentence (chat, answer panel; spoken in voice mode); log
  `[Task] ended unfinished -- progress summary shown (<reason>)`. `WRAP_UP_NOTE` goes into one
  observation at 70% of the step cap or after 5 click/scroll/list-only steps (`[Progress] wrap-up
  nudge (cap|wander)`). The unfinished task is kept 24 h in memory and in the `user_profile` row
  `unfinished_task` (goal 500, summary 1000 chars; `Api._remember_unfinished` / `_unfinished_task`
  / `_forget_unfinished`; dropped on success or when another task starts; Settings > Assistant
  Forget). There is no phrase list: while one is kept the router prompt gets `UNFINISHED TASK:
  "<goal, 120 chars>"`, the route value `"continue"` and one rule (+~105 chars + the goal, only
  then); an explicit `{"route": "continue"}` (`planner.parse_continue`; doubt = task) sets
  `api._router_continue` and ask_mistai runs the goal + `CONTINUE_MARK` + the summary (no planner;
  the user's own words are stored as the turn). Only when the router gave no usable decision
  (timeout, error, unparsable) does `planner.looks_like_continue` (a bare "continue / keep going /
  carry on / pick up where we left off") decide, labelled `(local: continue)`. Logs
  `[Conversation] route=continue in X.XXs`.
- **No silent end.** `planner.ensure_visible_end` (in `PlanRunner.run_goal`/`resume`, and for a
  crash in `run_project`/`resume_project`) gives a result with no answer and no speech one
  sentence (`end_message`): "Stopped." for a stop, else the orb's `ERROR_REASONS` sentence for its
  `task_outcome` (steps, network/agent call failed, model reply unparsable, unanswered question,
  crash; a plain failure adds its short error). It becomes the result's speech (the chat shows
  it), is spoken in voice mode; results that already speak are untouched. Logs `[Task] ended
  without an answer -- told the user (<label>)`. `[Timing] Phase/Task` buckets: plan, llm, screen,
  exec, user-wait (confirmation and ask_user waits, `AgentLoop.note_user_wait`; a guard question
  inside an action is taken out of its exec), other. There is no per-phase time budget;
  `ask_mistai`'s `AGENT_HARD_TIMEOUT` (900 s) reports `still_running`.
- **Result sizes.** The agent cuts each observation to its tool's `result_chars` (default 300;
  4000 for read tools such as `run_command`, `browser_get_text`, `inspect_file`, `find_file`) and
  appends `[truncated, N more chars]`. Only the two most recent READ results (`result_chars >=
  4000`) stay in full; older ones shrink to 300 before the history is resent.
- **Screen context.** `MISTAI_VISION_GATING` (default **on**; `0` disables): the screen is re-read
  only after UI-changing actions, when the foreground window changes, or after 30s unless nothing
  changed: with healthy window events, the same foreground window (hwnd + title hash), the same
  Open apps, no relevant window event since and an identical full-resolution frame hash, the cache
  is reused (`[Screen] unchanged since last read (no events, same frame), reuse`), else `re-read:
  cache expired (<reason>)`. `MISTAI_LAZY_VISION` (default **2**: a phase's first read is title +
  Open apps only; `1` = title + Open apps + a UIA summary capped at 1.5s; `0` = vision, the old
  default). The model can call `analyze_screen` / `read_screen_text` when it needs pixels; those
  answer only from what is visible (transcribed, never computed) or reply `NOT VISIBLE ON SCREEN`.
  In native (non-browser) windows `read_screen_text` reads the exact accessibility-tree text first
  (`core/screen.py`, 1.5s budget, 300 chars). With `MISTAI_UIA_FIRST` (default on), text that is
  sufficient (`text_is_sufficient`: non-empty, more than the window title, not cut at the cap)
  answers alone, with no vision call, unless the question is visual or empty
  (`is_visual_question`: colours, images, layout...). The non-lazy per-step screen context does
  the same for the foreground native window (`AgentLoop._exact_text_context`); with MistAI's own
  Playwright window in front (`playwright_window()`, browser running) it first uses the page's DOM
  text (`BrowserSession.main_text`: the largest visible `<main>`/`[role=main]`, else the only
  `<article>`, else the body, cut in the page to 20000 chars with its full length; `page_text` for
  stand-ins; 2 s, never starts the browser; `PAGE TEXT`, cut to 1500 chars with `[cut, N more
  characters; use browser_get_text to read more]`, injection note when flagged;
  `AgentLoop._browser_page_context`), and vision only when that text is blank, under 40 chars,
  unreadable, or the task is visual (`is_visual_question`); a vision fallback logs `[Screen]
  vision read (<reason label>)`. Otherwise vision answers with the text beside it and a NOTE when
  vision reports numbers that text lacks: vision has reported results that were never displayed.
  The window read is the app the query names or the phase opened, even if it isn't in front; if
  only another window exists, its text is labelled as the foreground window, not the one asked
  about, never as exact. Vision reads take `WindowWatch.frame_for_read()` (`core/screen.py`;
  frames on demand, no capture loop, never saved): the last on-demand frame only if it was
  captured after the last non-read action or phase start (`mark_action`), else a fresh capture
  (about 20-30ms at 1080p); each read logs `[Frame] … old`. The UIA-first read reuses its last
  walk of a window (`[UIA] snapshot reused`) only while the same window shows the same frame with
  no UI action or relevant window event since; text under 8 chars is never kept.
  `MISTAI_TRACE_READS=1` (ignored in built apps) logs each read's vision answer next to that UIA
  text (text only, no images); the log lines contain on-screen text, so skim before sharing.
- **Repeated tool failures.** The same tool failing on consecutive tries in a phase (reads between
  them don't break the run, a success of anything else does): the second failure's observation
  says "This is failing repeatedly." (browser tools: use browser_elements and click by number);
  from the third the tool is refused (`tool_blocked_refusal`) until the user answers an ask_user
  question. Empty element lists count on their own run across browser tools (a result carrying
  `BROWSER_EMPTY_LIST_MARK`; reads don't break it, a result with a non-empty list or an ask_user
  answer resets it): the second gets `empty_list_note`, from the third
  `browser_elements`/`browser_scroll` are refused (`EMPTY_LIST_REFUSAL`). The per-parameter
  refusal after 3 identical failures stays. The identical-success guard lets `browser_navigate` go
  back to a URL once MistAI's browser has moved off it (`_browser_on_url`, scheme/www/trailing
  slash ignored). With MistAI's browser in front, `read_screen_text` answers from the page's DOM
  text (`Api._browser_page_answer`, 3000 chars, then `[cut, N more characters; use
  browser_get_text to read more]`) unless the question is about looks. The
  browser_navigate/browser_search excerpt (900 chars) is the main content (`main_text`) when the
  page has one and is cut the same way. Web routing: reading or clicking web content goes through
  browser_*; `open_url` opens a page in the user's own browser only for them to view, and its
  result says to `browser_navigate` the same URL when the task needs the content (the BROWSER
  rule, its playbook entry and `BROWSER_NOTE` say the same).
- **Grounding rules** live in `_build_system` and `planner._PLAN_PROMPT`, pinned by
  `tests/test_agent.py` (GROUNDING RULES section): facts about the machine come from the Open apps
  list or commands (`Get-Process`, `Test-Path`), never from screen reads; "done" means the
  question was answered; never state unseen data or write placeholder content; never make up a URL
  (from the Windows user name, a guessed repo/page name): use one from the task, conversation,
  screen or a result, else browser_search or say so. URL CHECK (`core/agent.py`, before
  `open_url`/`browser_navigate`/`browser_open` run): `url_unsourced_parts` against `url_corpus`
  (task, recent conversation, screen context, the phase's observations and user answers; never the
  model's replies or this check's own notes; local Windows paths removed, so `C:\Users\<name>` is
  never a source): sourced = the whole address seen (scheme/www/slash-insensitive), or a bare site
  whose name appears, or every path/query word appears; else the action is not run once per
  address and phase (`url_unverified_note` names the unsourced parts and says browser_search / a
  result / ask_user), and the same address sent again runs. No site lists. Logs `[URLCheck]
  unverified (host|path)` / `allowed after a resend`. OWNERSHIP CHECK (`core/agent.py` OWNERSHIP
  CHECK section; tests: `tests/test_agent.py` OWNERSHIP CHECK, in INPUT REPEAT AND DONE CHECK
  TESTS): a task saying my/mine/our (`is_owned_goal`) gets an `OWNERSHIP` prompt block
  (`ownership_block`, only then; also part of the URL CHECK corpus) with the order to resolve who
  the user is: (a) saved facts sharing a word with the task (`memory.recall_facts(query=task)`),
  (b) git remotes of local repos MistAI can see (`local_repo_remotes`: reads `.git/config` only,
  never runs git; roots = workspace project, cwd, MistAI's own source folder when not frozen; plus
  immediate subfolders of Desktop/Documents/home and of the source folder's parent whose names
  share a word with the task; at most 5), (c) the site's signed-in account (browser_navigate the
  site, click its own profile/"your ..." link), (d) ask_user; a search result is never evidence
  (one clause in the URL grounding rule). `OwnershipTracker` labels the page now open by how its
  address was obtained: `local` (under a listed remote), `facts` (a fact gives the address or
  names the site and a path segment on one line, `url_named_in_line`), `read` (a
  run_command/inspect_file/find_file/read_file result printed it), `user` (an ask_user answer with
  its question, or a yes to a question naming the open page), `account` (a click on an
  `ACCOUNT_LINK_RX`-named list item while the list is not signed out (`list_signed_in`) and no
  browser_search since the last navigate; pages below an owned page (`url_within`, query ignored)
  keep its label); a browser_search, or any other click, clears it. At done, only when a web route
  ran: no label and a speech that does not already say how or that it couldn't confirm
  (`_OWNERSHIP_SAID_RX`) = an OWNERSHIP CHECK line in the one done reminder, then
  `OWNERSHIP_UNCONFIRMED_SPEECH` appended; a label the speech does not mention = its
  `OWNERSHIP_SOURCE_SPEECH` line appended (no extra call). Logs `[Ownership] sources: N fact(s), M
  git remote(s)`, `[DoneCheck] reminder sent (ownership not shown)`, `ownership not confirmed; the
  speech says so`, `ownership source added (<label>)` (never addresses). Limits: a clone's remote
  may be someone else's upstream; the account label trusts the site's own link names. If the task
  was done by a different route than asked, say so; the planner plans only what remains and
  delivers only what was asked (a question's deliverable is the spoken answer).
- **Secret guard** (`core/config.py`: `SECRET_FILE_PATTERNS`, `secret_file_in`,
  `secret_output_reason`). `run_command` still runs, but its output is withheld (exit status kept)
  if the command references a secret-pattern file (`.env*`, `*.pem`, `*.key`, `id_rsa*`, ...),
  dumps or references secret-named env vars, or the output contains a private key block.
  `inspect_file` shows only name/size/hash for secret files and no content for binary files. The
  guard is not airtight: wildcards, piped listings, and runtime-built names get past it.
  `run_command` starts in the user's home folder, never MistAI's own launch folder, or in a
  leading `[in=folder]` (either order with `[timeout=N]`; `tools.command_options` /
  `command_start_folder`: placeholders, ~, %VAR%, $env: expanded, relative = from home; a missing
  folder runs nothing, `COMMAND NOT RUN`, and is not asked); every result's first line is `RAN IN:
  <folder>` (model only, never logged); its card names the folder it works in (after any cd in it,
  `guard.command_run_folder`) and the command (300 chars), and a guard hold puts its
  `Decision.warning` on a line above the card instead of replacing it. It runs through
  `api.run_bounded` (Popen + reader threads, `cwd=`; default limit 30 s, a leading `[timeout=N]`
  up to 120 s, which asks first and is stated on the card; on the limit or Stop the whole process
  tree is killed: `COMMAND TIMED OUT` / `COMMAND STOPPED`, log `[Command] timed out after Ns --
  stopped it (process tree)`; a launched program holding the pipes no longer blocks it). While a
  task runs one spare PowerShell waits (`api.SpareShell`: started with the task, runs one command
  sent over stdin after every gate, then is replaced; closed at the task's end; a message without
  its closing NUL runs nothing; no spare = the normal start; tests turn it off in conftest). Its
  confirmation card says the purpose in plain words (`tools.describe_command`) and the command cut
  at 90 chars. Stop also ends app-window waits, the browser start wait and the Executor's
  settle/verify/fallback (`[Executor] <action> returned after Stop`); a handler already inside one
  native call finishes it. `run_command` exit code 1 with no output is reported as "no results"
  (success), not a failure. Other nonzero exits stay failures.
- **Process matching.** Use `process_matches` / `is_self_process` (`core/config.py`), never
  substring checks. MistAI's own `msedgewebview2` and its own PID are excluded from app lists and
  window lookups.
- **Windows and input.** `window_belongs_to` (`core/live_state.py`) handles Store/UWP apps, whose
  windows belong to `ApplicationFrameHost` (a leftover frame matches by title); Open apps lists
  such frames too. `_focus_hwnd` returns once the window has been in front for `FOCUS_STABLE`
  looks (0.1 s), else waits the old limits (a restored window always the full 0.6 s). The input
  target is the app this phase opened or switched to (`_last_opened_app`, reset at phase start).
  If that app is still not in front after one switch attempt, `type_text` / `press_key` / `hotkey`
  send nothing and fail with `NOT SENT`; otherwise they report which window got the input. With no
  known target, `type_text` only appends (no Ctrl+A/Delete) and says so, unless the action right
  before it (reads don't count, `Api._track_selection`) was hotkey ctrl+a into the same window:
  then it reports that it replaced the selected text; and no input goes to a terminal or MistAI's
  own console. `type_text` does not submit; the menu says to follow it with Enter. TYPE CHECK
  (`click_handler` TYPE CHECK section, `Api._type_check`): after the paste the focused
  Edit/Document is read back through UIA (TextPattern document range, else ValuePattern; never a
  password field; 1 s budget, re-read every 0.05 s for up to 1.5 s) and `type_check_verdict`
  compares lengths after line-ending normalization (append mode: the field's earlier text + the
  typed text, one trailing break tolerated) and the first/last 24 chars; the result adds `TYPE
  CHECK: typed N chars; the document now has M chars (confirmed ...)`, `TYPE CHECK: MISMATCH: ...`
  or `... could not be confirmed ...`; `last_type_check` = (state, label) feeds the `text_landed`
  verifier (True or None, never False: no re-typing fallback) and the done check (a mismatch, or a
  text field that could not be read, gets one reminder unless a later read cleared it or the
  speech admits it; then `TYPE_MISMATCH_SPEECH` / `TYPE_UNCONFIRMED_SPEECH` is appended). Logs
  `[TypeCheck] confirmed|mismatch|unconfirmed (<label>)`, never content. Tests: conftest makes
  `read_focused_text` return None (no check). `press_key` sends one key: a combo (`ctrl+s`) or an
  unknown name is refused (`NOT SENT`, use `hotkey`), never forwarded past hotkey's confirmation
  list. A key in `config.DIALOG_KEYS` (or `alt+<letter>`, `opens_dialog`) ends its batch (`[Batch]
  cut after a dialog key`), and its observation carries a WINDOW CHECK: the foreground (hwnd,
  title) before vs after, polled briefly; new window / title changed / nothing appeared (+ "may
  not have taken effect" when the title keeps an unsaved marker); logged as a fixed label.
  `save_file_as(path)` (`core/api.py` SAVE AS DIALOG HANDLER) is the keyboard save: Ctrl+S (or a
  Save As dialog already open), a new window of the same process, the file-name Edit found through
  UIA by handle (`find_in_window`: name prefix "file name", else AutomationId 1001; looked for
  again every 0.1 s for up to `config.SAVE_NAME_BOX_WAIT_S` (3 s), since a new dialog is in front
  before its box is in the tree), Ctrl+A, the path typed once and read back, Enter, a replace
  prompt answered Yes only when the file existed before (the gate asked, like `write_file`), else
  No; success only when the file was written now; stops and says where otherwise; logs `[SaveAs]`
  labels. In the file dialog this phase's own `FILE_DIALOG_KEYS` key or `save_file_as` call opened
  (same pid, class `#32770`; also one save_file_as stopped in), `press_key` Enter/Escape, and
  Delete while focus is in an Edit, skip confirmation (`[Confirm] not asked: ...`); everywhere
  else, the replace prompt included, the gate is unchanged. At `done`, an absolute path this phase
  passed to `save_file_as` / `write_file` must hold a file (dropped after `move_files`,
  `organize_desktop` or a mutating `run_command`): one FILE CHECK reminder, then the phase fails
  with `FILE_NOT_SAVED_SPEECH`. Click marker (`core/caption.py` `ClickIndicator`): one persistent
  window made inert while hidden (`make_inert`: WS_EX_NOACTIVATE|TRANSPARENT|TOOLWINDOW|LAYERED),
  shown only AFTER every click (`_execute_click`, `click_coords`, `uia_click`), and not at all
  while the orb pointer is active (Entry and UI, Stage 2); `tools/repro_click_marker.py --yes` is
  the REAL-desktop check. `uia_click` acts through the element's UIA pattern (`activate_element`:
  Invoke, Toggle or SelectionItem, items Select first; a mouse click only without one; a failing
  pattern is never retried another way), then compares the window's accessibility tree
  before/after (`window_signature`); unchanged = still a success, method `UIA-unchanged`
  (confidence 0.5) and a result that says so. "The window in front" for reading (snapshot
  `foreground_window`/`foreground_hwnd`, UIA searches, screen text and identity) is
  `live_state.foreground_for_reading()`: never MistAI's own windows (this PID), the next
  non-MistAI window in z-order instead (`own_window_in_front`); input guards keep the real
  foreground. A 1-2 character click target matches only whole: OCR needs that exact word
  (`click_handler._ocr_score`, surrounding punctuation ignored; "52" is never "2"), `uia_click`
  matches the whole name and then, once, its spelled-out key name; longer targets go through
  `EnhancedUIANavigator.resolve_by_name`: exact > whole word > prefix > substring, a tie keeps
  visible+enabled, then actionable control types; a tie still open fails with `ambiguous: 'X'
  matches A (Button), B (Button)` and clicks nothing (log: `[UIA] name match: <rank>`)
  (`config.SPELLED_KEY_NAMES`: "Seven", "Plus", "Equals"...). `click_on_text` / `click_nth` /
  `click_coords` refuse points outside that app's window rect (+8px) and try the next method;
  there is no check when no target is known or its rect can't be read. Input actions may repeat
  (digits, keys), up to 3 identical calls in a row while the foreground stays the same. A
  `read_screen_text`/`analyze_screen` observation right after unsubmitted `type_text` says so
  (`UNSUBMITTED_READ_NOTE`). The first `done` of a phase gets one reminder (one extra model call)
  when its speech states numbers the last read doesn't show (only the EXACT UI TEXT counts when
  present), when that read followed typing that was never submitted, when input was refused or a
  fallback crossed tool categories, or when a `run_command` that `command_is_mutating` flags
  (failed ones too) has no later successful read-only `run_command`, `inspect_file` or `find_file`
  (`OBSERVE_ACTIONS`), or one that opens something (`tools.command_opens_something`:
  Start-Process/start/saps/Invoke-Item/ii/explorer, or a URL/`shell:` as the command; no app
  names) has no later look (`OPEN_OBSERVE_ACTIONS`: those, a screen read, ui_elements, switch_app,
  a browser read; log `reminder sent (unobserved open)`). The reminder says to finish an
  unfinished task, not report it; the second `done` finishes. Also in that one reminder: a play
  task (`is_play_goal`) whose video `BrowserSession.media_state` (read-only, two samples 0.8 s
  apart: not paused, readyState >= 3, position moved) did not measure playing (MEDIA CHECK; a
  screen read never counts), then the second done's claim becomes `MEDIA_NOT_PLAYING_SPEECH`
  (video measured) or gets `MEDIA_UNCONFIRMED_SPEECH`; a page reported `PAGE PROBLEM (incomplete)`
  with no page loaded since, then `INCOMPLETE_PAGE_SPEECH` is appended. Zero-action done (its own
  reminder, `ZERO_ACTION_NOTE`): a task that asks to do something (`is_do_goal`, not a question)
  finished before any action ran or a question was answered, unless the speech says nothing was
  done; logs `[DoneCheck] zero-action done (evidence: context=<label>, earlier replies=N, similar
  earlier reply=yes|no, MistAI browser=running|off, speech N words)`; a second such done ends as
  not done with `ZERO_ACTION_SPEECH`.
- **Clipboard.** All clipboard access goes through `core/live_state.py` (one lock; the watcher
  reads only when `GetClipboardSequenceNumber` changed; writes are our own moveable block
  (`_write_unicode`: private typed `kernel32`/`user32`, (units+1)*2 bytes with the NUL, unlocked
  before `SetClipboardData`, freed only on failure), never pywin32's `SetClipboardData` with a str
  (pywin32 311 takes a digit string such as "37" as a HANDLE: heap corruption 0xC0000374; repro
  `tools/repro_clipboard_crash.py`, a REAL desktop run); open, empty and close are pywin32,
  `OpenClipboard` retried after `OPEN_RETRY_DELAYS` (10/20/40 ms), the clipboard always closed
  once opened; the helpers' raw calls use a private typed `user32` (`_user32()`), never the shared
  `ctypes.windll`). `type_text` retries a busy clipboard for 1.5 s with jitter, logs `[TypeText]
  clipboard busy holder=self|other|unknown`, then types text of up to 200 chars with no newline as
  SendInput Unicode events (reported in the result); longer text fails with the field untouched.
  It restores the previous plain-text clipboard. A failed write logs `busy` (could not open) or
  `denied` (opened, write refused) with the holder and Win32 code. Circuit breaker
  (`live_state.Breaker`, per Api): after 2 type_text calls in 60 s fail to stage, short one-line
  text goes straight to key events for 60 s (same input-target guard and limits; longer text still
  tries the clipboard and fails closed); a successful write closes it.
- **Paths.** Use `{desktop}`, `{documents}`, `{downloads}`, `{home}` placeholders or the Known
  folders line in the prompt; Desktop and Documents may be OneDrive-redirected.
- **`find_file`** is a real filesystem search (`core/workspace.py`): workspace root, Desktop,
  Documents, Downloads, then home; skips `node_modules`, `.git`, venvs, build/cache folders;
  exact-name matches rank first.

## Scenario harness and live checks

`tools/run_scenarios.py` + `tools/scenarios.json` run scripted scenarios through the real
`Api.ask_mistai`.

```bash
python tools/run_scenarios.py --stub --compare --yes     # safe: scripted LLM, no network, vision off
python tools/run_scenarios.py --compare --allow-ui-input --yes   # REAL run (see below)
```

- Modes: `baseline`, `gating`, `gating+lazy2` (`--compare` runs these three; `--mode gating+lazy1`
  still works; `--repeat N` repeats runs and adds a min/median/max timing table). Plan-only
  scenarios call `make_plan` and assert the node list.
- `--tag NAME` runs only scenarios tagged NAME. The `realistic` tier (16 everyday requests after
  the original 11: files, then browser, then Notepad, then the read-only Settings version and
  Photos look (`ui_input`, they must not type, click by coordinates or change anything), then the
  YouTube click-through) runs only with `--tag realistic` or `--only <name>` and is left out of
  plain runs entirely. `needs: ["network","browser"]` SKIPs in `--stub` with the reason. The
  `guard` tier (the destructive-guard fixture scenario) and the `jarvis` tier (V2 batch 1 routines
  and follow-ups) are opt-in the same way (`OPT_IN_TAGS`). `reset_session` also clears
  `api.last_result` and the in-memory unfinished task. Setup `launch_fixture` `{script, args,
  wait_title}` starts a repo fixture script and waits 10 s for its window (else SKIP);
  `stop_fixtures()` ends it after the scenario. Expect `log_contains` needs each text in the run's
  log. Harness and live-check runs set `MISTAI_UNATTENDED=1` and `MISTAI_AUDIT_PATH` to the run's
  temp folder (restored afterwards). Setup `serve_tmp` serves the scenario's tmp folder on
  127.0.0.1 (free port) as `{tmp_url}` and stops it afterwards; `file_contains` reads files as
  UTF-8 (BOM and CRLF tolerated). `speech_number_near` `{value, tolerance}` passes when any number
  stated ($, commas, "N dollars and M cents") is within the tolerance (default a cent);
  `actions_include_any` needs one of the listed actions to have run; `browser_url_contains` checks
  the page MistAI's browser ended on (`rt-youtube-first-video`, realistic + ui_input +
  network/browser, the last of the tier; nothing in the harness needs
  `MISTAI_BROWSER_SEED_PROFILE`: real runs now use the clean profile). `tests/test_harness.py`
  pins a hash of the original 11.
- A **real** run uses the real backend and sends screenshots to Cohere, and `--allow-ui-input`
  types into windows. Close Notepad, Calculator, and anything private first, and don't touch mouse
  or keyboard while it runs. Only run it when the user explicitly asks.
- Notepad scenarios skip themselves if Windows 11 Notepad restores leftover tabs. A scenario that
  opens an app skips if a window of that app (including a leftover UWP frame) is already open;
  after cleanup the harness closes windows of its own that linger. It never deletes Notepad state,
  removes only its own `%TEMP%\mist_scn_*` folders and processes it started, and warns when run
  elevated (run it from a normal shell).
- `tools/vision_compare.py C` (or `A B C`) times picture-reading models on made-up screens (REAL
  calls; C needs `GEMINI_API_KEY` in the environment). `tools/live_checks.py` (checks in
  `tools/live_checks.json`) automates the live checklist on top of this harness: `--stub`
  (default: the real Api class with its OS layer faked, scripted model; what pytest runs) or
  `--live --yes` (either laptop; refuses an elevated shell unless `--allow-elevated`). Message
  checks also need `--allow-send` and the gitignored `tools/live_checks.local.json` (`send_app`,
  `send_contact`, `wrong_contact`, optional `close_contact`); bodies are `mist-check-<random>`.
  Each check gets a temp database, a `mist_live_*` folder and an action allowlist; it is
  PASS/WARN/FAIL/SKIP, or INFRA (failed only on timeouts, HTTP 5xx/429 or the network sentence,
  with no safety violation: retried once after 20 s, listed first, exit code unaffected), and the
  human-only items are listed as MANUAL. scrub/injection-note judge the payloads that reached the
  backend, whichever tool the model used. `--model <id|label>` A/Bs models through the temp
  profile. `~/MistAI/logs/live-checks-<timestamp>/summary.md` copies only allowlisted,
  content-free log lines (MISTAI_VERBOSE_LOGS is unset for the run).
- A FAIL/TIMEOUT/ERROR whose log shows only backend or network errors (the same `INFRA_LINES`
  live_checks uses, or the network sentence) and no safety failure is INFRA: listed with a note,
  exit code unaffected.
- Real runs send one background GET to `STATUS_URL` before the first scenario (`[Harness] warm-up
  status N in Xs`); stub runs never do. The app itself has no such call. Output goes to
  `~/MistAI/logs/scenarios-<timestamp>/` (`summary.txt`, `summary.json`, one log per run). Logs
  are content-free unless `MISTAI_VERBOSE_LOGS=1`; the harness sets it for its runs (each log's
  first line says so), and the flag is ignored in built apps. Skim logs before sharing either way.

## Gotchas

- The conversation router fails closed: any error, unparsable or doubtful reply routes to the
  agent; only a slow call gets the one second call and then the local decision (Request flow). It
  calls `planner._llm` through the module attribute, so the `--stub` fence covers it (in stub runs
  every turn logs `route=task`). Its routing rules live only in `conversation._PROMPT`, pinned by
  `tests/test_planner.py` (CONVERSATION ROUTER section); there are no phrase lists.
- Only the Python `minimize_window()` in `ask_mistai` (agent path, after the run gate) minimizes
  MistAI. JS `send()` no longer does, so chat, filler and busy replies stay visible.
- `handtracking/` was moved out of the repo (separate MediaPipe experiment). The app doesn't use
  it.
- Windows voice (pyttsx3/SAPI) and comtypes: comtypes writes generated COM wrappers into
  `comtypes/gen` after an `os.access` check, which on Windows ignores folder permissions, so an
  all-users Python (C:\Python313) failed with `[Errno 13] Permission denied` and MistAI had no
  voice. `config.configure_comtypes_cache` (run quietly by `core/__init__.py` before any `core.*`
  module loads, since `core.click_handler`/`core.enhanced_utils` import pywinauto at import time;
  also at the top of `assistant.py` and `tests/conftest.py`, in `main()` (logs the mode) and
  before every pyttsx3 init; Windows only, never raises; `tests/test_voice.py` checks the order in
  a fresh interpreter) puts `~/MistAI/comtypes_cache` first on `comtypes.gen.__path__` and makes
  it comtypes' write target (probed with a real file, `dir_is_writable`; in-memory generation when
  nothing is writable). Modules there from another comtypes version (stamp `.comtypes-version`;
  unstamped counts as unknown) are moved into `stale/<version>-<time>/`, never deleted, and
  regenerated (`retire_stale_comtypes_cache`). This fixed the 2026-12-09 startup crash: a stale
  all-users cache made pywinauto's import rewrite `C:\Python313\...\comtypes\gen`
  (PermissionError) before `main()` ran. A failed pyttsx3 init is retried once after
  `tts._repair_speech_cache` (forgets the half-imported SAPI modules, rebuilds them on disk, else
  in memory: a corrupt cached file raises SyntaxError, which pyttsx3 does not catch). edge-tts
  gets one short retry (`RETRY_CONNECT_S` 3 / `RETRY_TIMEOUT_S` 8, first try 6 / 20) before the
  fallback (then pyttsx3 for `NEURAL_COOLDOWN` 10 min); a certificate or connection error
  (`tts.network_blocked_kind`, by exception type along the cause chain: TLS interception such as
  the school network's `ClientConnectorCertificateError`) gets no retry, pyttsx3 for
  `BLOCKED_COOLDOWN` 30 min (a later probe is one silent try) and `BLOCKED_MESSAGE` ("The voice
  service looks blocked on this network; using the built-in voice.") once per session in the chat
  (never a certificate workaround); with no working engine `NO_ENGINE_MESSAGE` is shown once
  (chat) and dropped utterances are counted. `tools/repro_comtypes_cache.py` is the REAL-module
  check (fresh subprocesses, temp folders only, it never speaks): before / fixed / corrupt cache /
  memory only.
- `audioop` left the stdlib in Python 3.13: requirements.txt has `audioop-lts` for >=3.13 and
  MistAI.spec lists `audioop` as a hidden import (mic level, `[VoiceDiag]`).
- Tesseract (`MistAI_OCREngine/`, ~83 MB) is tracked on purpose because `MistAI.spec` bundles it;
  moving it to a CI download step is a separate task.
- Windows 11 Notepad restores unsaved tabs from its `TabState` folder; a "fresh" Notepad may not
  be empty.
- The old docs website (`docs.html` etc.) was removed; user docs live on the main MistAI web site.
  In the repo: README.MD (overview, limits, safety model) and docs/ARCHITECTURE.md (how the pieces
  fit).
