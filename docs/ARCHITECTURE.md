# MistAI architecture

For someone reading the code for the first time. CLAUDE.md has the full list
of settings and the rules the tests pin; this file explains how the pieces
fit.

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
theirs, the event bus (`core/live_state.py`) has one dispatch thread,
`LiveStateTracker` has its 1 s poll plus a WinEvent hook thread (window
events that let settles end early and an unchanged screen skip a re-read;
screen frames are captured on demand by `WindowWatch`), and the
floating orb has a 4 Hz control thread plus a per-flight animation thread.
`Api._agent_lock` is the run gate: one task at a time; a second request is
answered "I'm still working on ..." instead of queued.

## A request, end to end

1. **`Api.ask_mistai(message)`** (core/api.py). In this order, without any
   model call: a typed "stop", the Welcome home phrase, "resume <name>", a
   saved routine's exact name or trigger (it runs as a task: run gate,
   planner `plan_from_lines`, every safety gate), fixed filler replies
   ("thanks").
2. **Router** (`core/planner.py` `try_chat`): one small model call
   returns `{"route": "chat"|"task"|"screen", "reply"}`. Chat replies are
   answered at once. `"screen"` (a question only about what is visible now,
   with no action word in the message: `screen_question_ok`) goes to
   `Api.answer_screen_question`: the window in front's exact text, then ONE
   backend call, or ONE Cohere call on the masked frame when the text is
   thin or the question is visual; nothing at all when that window is a
   never-read app's. While an unfinished task is kept (24 h, `user_profile`
   `unfinished_task`) the prompt names it and may answer `"continue"`,
   which runs that goal with its progress summary. Anything doubtful,
   failed or slow (`MISTAI_CHAT_TIMEOUT`, default 5 s) goes to the agent;
   the log line says why (`route=task in 5.01s (timeout)`). The router and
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
     action, then the confirmation gate;
   - `Executor.run`, then an observation appended to the history (result
     text cut to the tool's `result_chars`, notes for unsubmitted typing,
     credentials, instruction-like text, contradictions).
   - A `done` is checked once: if its answer states numbers the last read
     doesn't show, follows unsubmitted typing, has no answer to a question,
     or input went astray, the model gets one reminder.
5. **`Executor.run`** (`core/executor.py`): reroutes UIA actions to OCR in
   browsers, calls `Api._exec_sync`, waits the tool's settle time, runs the
   ground-truth verifier (`core/executor.py`), scores confidence, and falls
   back to the tool's `fallback_tools` when confidence is low.
6. **`Api._exec_sync`** dispatches to an `_act_*` handler, which reports its
   detail in `api.last_result_text`.

## Where the code lives

| area | files |
|---|---|
| UI pages (main, floating orb, panels) | `ui/html.py` |
| glue, handlers, voice, settings | `core/api.py` (`Api` plus its browser, system, window, Welcome home and initiative (routines, briefing, `notify_user`) mixin classes) |
| router / planner | `core/planner.py` (conversation router, planner, `PlanRunner`) |
| loop / execution / verification | `core/agent.py`, `core/executor.py` (`Executor` and the verifiers) |
| tool metadata and the confirmation rule | `core/tools.py` (`SPECS`, `requires_confirmation`) |
| screen | `core/screen.py` (frame buffer, Cohere vision, accessibility text), `core/click_handler.py` (OCR/UIA/vision clicks, UIA navigator) |
| browser | `core/browser_session.py` (Playwright Firefox, own profile) |
| live state and events | `core/live_state.py` (event bus, clipboard owner, live state, watchers) |
| storage | `core/memory.py` (Memory incl. routines, TaskMemory, TaskStore), `core/tools.py` stats (SQLite in `~/MistAI/memory.db`, or `MISTAI_DB_PATH`) |
| settings and pure helpers | `core/config.py` (also the backend URL/key choice) |
| voice | `core/tts.py` (speech, voice-turn timing, wake recalibration) |
| files and projects | `core/workspace.py` (workspace state, `find_file` search) |
| overlays | `core/caption.py` (shared Tk root, splash, click indicator) |
| floating orb and panels | `core/floating_orb.py` (window, geometry, spring motion, panels) |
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

All in the loop, before `Executor.run`:
`ToolRegistry.requires_confirmation` decides (destructive specs, mutating
commands, overwriting files, dangerous click text, raw-coordinate clicks,
Enter unless `Api.enter_target_is_safe()`), and `Api.ask_confirmation` asks
with Yes/No buttons; unclear twice = the phase ends. `quick_message` has its
own setting (`ask_before_sending`: always / when unsure / never) and checks
the recipient on screen before typing and again right before Enter. Input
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
