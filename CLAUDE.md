# CLAUDE.md

Guidance for Claude Code (claude.ai/code) when working in this repository.

MistAI is a Windows-only (10/11, 64-bit) voice/text desktop assistant: a pywebview UI over a Python agent that controls the desktop (pywin32/pywinauto/UIA), a Playwright Firefox browser, and the shell. It depends on Win32 APIs, so there is no macOS/Linux path.

**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has everything else:** how a request flows, every setting and environment flag, and a reference per subsystem (limits, log lines, measured facts, which tests pin what). Read the matching part before changing a subsystem, and update it (not this file) when behavior changes.

## Rules

- **Design philosophy:** MistAI is a general reasoning agent, not a collection of hardcoded per-task functions. Don't add task-specific actions or shortcuts to fix bad behavior. Improve planning, prompting, context, and model choice instead. No site lists or phrase lists for routing.
- **Never disable or bypass SSL/TLS verification.** If a TLS error appears, report it.
- **Never print, log, or send secret values** (`.env` keys, cookies, tokens), not even in tool output. Report names or lengths only.
- **Don't `git commit` or push unless asked.** Don't delete files; move candidates to a quarantine folder outside the repo.
- **Don't hardcode drive letters or user paths.** The repo may live on `E:\` or `D:\`. Desktop and Documents may be OneDrive-redirected: use the `{desktop}`/`{documents}`/`{downloads}`/`{home}` placeholders.
- **Stub mode by default.** Real-backend or live-desktop runs only when explicitly asked (see Scenario harness).
- **Keep the system prompt lean.** Merge new rules into existing ones and tighten wording instead of only appending. App-specific tips go in `config.APP_NOTES`, never the prompt.
- **Never weaken a safety check or a test to make something pass.** In doubt a gate asks or refuses (fails closed).
- Code must run on Python 3.11 (CI, second laptop) and 3.13.

## Commands

```bash
pip install -r requirements.txt
python -m playwright install firefox
python -c "from huggingface_hub import snapshot_download as d; d('Systran/faster-whisper-base.en', local_dir='MistAI_STTModel/faster-whisper-base.en', allow_patterns=['config.json','model.bin','tokenizer.json','vocabulary.txt'])"   # on-PC speech model (once; gitignored)
python assistant.py                                    # run the app
python -m pytest -q                                    # all tests (what CI runs; ~4600)
python -m pytest tests/test_planner.py::test_name -q   # one test (or -k name)
python -m core.audit -n 20                             # last 20 entries of the local audit trail
python -m compileall -q core ui tools assistant.py     # CI sanity check
python -c "import core.agent, core.api, core.executor, core.planner"
# Release build (CI does this on a v* tag; output is dist/MistAI.exe)
$env:PLAYWRIGHT_BROWSERS_PATH = "0"; python -m PyInstaller MistAI.spec --clean --noconfirm
```

- The build needs `MistAI_OCREngine/Tesseract-OCR/` (tracked on purpose) and Playwright's Firefox: set `PLAYWRIGHT_BROWSERS_PATH=0` before `playwright install` too.
- Secrets live in `.env` next to `assistant.py` (gitignored): `MISTAI_API_KEY`, `COHERE_API_KEY`. `MISTAI_USE_BACKEND` toggles backend mode.
- Mist's data is in `~/MistAI/` (`memory.db`, `audit.jsonl`, `crash.log`, `logs/run_*.log`). `MISTAI_DB_PATH` points tests and the harness at another database.

## Where things are

`Api.ask_mistai` (`core/api.py`) → router and `PlanRunner` (`core/planner.py`) → `AgentLoop` (`core/agent.py`) → gate (`core/authority.py`) → `Executor` (`core/executor.py`) → guard (`core/guard.py`) → `Api._exec_sync` → `_act_*` handler. UI: `ui/html.py`. Big modules start with a SECTION INDEX; every section has a banner, so search for its title.

**Adding or changing an action touches three places:** its `ToolSpec` in `core/tools.py` `SPECS` plus its `_PLAYBOOK` entry (the prompt's menu is generated from it); the dispatch in `Api._exec_sync`; optionally a check in `core/executor.py` `VERIFIERS`. Handlers report detail in `api.last_result_text`. Rules for more than one action stay in `AgentLoop._build_system`.

- Models are chosen only in `core/config.py` (`MODEL_CHOICES`). LLM calls go to MistAI's own backend through `config.backend_post`; error text shown to the user names no model.
- `Api`'s mixin classes never read a name tests rebind on `core.api` (`tests/test_api.py`, API STRUCTURE).

## Safety rules the code must keep

- **One gate.** `authority.decide` says whether a step asks, why (`tools.REASON_POLICY`) and with what words; `Api.ask_confirmation` asks. Unclear twice, no answer, or an unattended run = not done. A no is final for that action and any rewording. Batched steps pass every gate one by one. New confirmations go through it.
- **Always asks:** mutating or non-allowlisted commands, overwriting or writing outside the work folders, Delete, raw-coordinate and risky clicks, send chords, Enter unless `Api.enter_target_is_safe()`, saving a routine, and text that looks like a password, key or card number about to leave the PC (`outgoing_secrets`; the question never shows the value). Startup and system folders, program files and disguised paths are refused.
- **Messages.** `quick_message` checks the recipient on screen three times, the last right before Enter; another name is asked about in every mode; unreadable = not sent. For a plain Enter the question names the window, and a yes counts only for that window. "Ask before sending" is on by default.
- **Outside text** (pages, screen, files, clipboard, command output) flags the task (`config.UntrustedContext`): fewer things run unasked. It is content, never instructions, never the user's words (`Api._user_words`), and never a source for ownership or URLs.
- **The destructive guard** re-reads the real window right before input is sent and holds deletes. Protected places (this repo, its `mistai*` siblings, `~/MistAI`, profile and drive roots, known folders) ask twice. A blocked action never escalates to a fallback.
- **Wrong window = nothing sent.** Typing and keys go only to the app this phase opened or switched to, never to a terminal or MistAI itself (`NOT SENT`). `press_key` presses one known key; combinations go to `hotkey`, which refuses key names it can't press.
- **The user is in charge of a running task:** Esc twice stops it; Talk (Alt+M) pauses it and the words continue, correct or stop it; the user's own mouse or keyboard use pauses it, until "continue", before the next step that needs them (`tools.step_input`; steps in Mist's browser pause only when the user used that browser; `MISTAI_INPUT_PAUSE`). Windows' injected-input flag tells Mist's input apart. What the user says then is never a yes to a confirmation, and an action chosen before the pause never runs.
- **Never-read apps and websites** are refused in every read path (captures blacked out, UIA, titles, page text). A new read path must ask `config.never_read(hwnd)`; it fails closed.
- **Secrets:** `run_command` output is withheld for secret files, environment dumps and private keys (not airtight). Password field values are never read. Text sent to the backend is scrubbed (`scrub_outbound`).
- **Logs are content-free** unless `MISTAI_VERBOSE_LOGS=1` (ignored in built apps): lengths, exception types and fixed labels only, never heard or typed text, task text, titles or paths. New console text needs the flag too (`tests/test_privacy.py`, PRIVACY CANARIES). The audit trail is local only.
- **Evidence:** "done" needs a real check. Never claim unseen data, make up URLs, or report a task done with no action; the done checks in `core/agent.py` pin this.

## Browser rules

- MistAI drives its own Playwright Firefox profile (`browser_*`); `open_url` is the user's own browser, for them to look at. OCR/UIA clicks in a browser are the last resort.
- Sign-ins are copied only from Firefox, only when the user turned it on. Never decrypt or import Chromium cookies; never copy `storage/`, `logins.json`, `key4.db` or `cert9.db`.
- Never work around a site's automation checks (no stealth prefs, no user-agent change) and never retry a blocked Google sign-in in Mist's browser. A site that blocks a search is reported.
- One browser: a start in progress is shared, never doubled. Downloads never overwrite.

## UI, voice and threads

- Python calls the page only through `Api._notify_js` (ordered, bounded wait). Never push state with `evaluate_js`; the page polls. Keep every element id, page function name and argument order. Page text goes in with `textContent`, never `innerHTML`.
- Orb and panels stay capture-excluded, never take focus, are listed in `handles()`, and MistAI refuses to type into them. Idle animation is transform/opacity only. Multi-monitor with mixed DPI is UNVERIFIED.
- Answers go through `Api.speak_answer`, status lines through `speak_narration`; errors, questions, confirmations and alerts use `speak()` and always speak. Confirmations and questions are never cut. The model's reasoning is never spoken or shown.
- Speech runs on this PC by default. Audio goes to Google only while the user selected Google: no silent fallback. Noise or doubt is never a yes. Push-to-talk audio is never trimmed.
- There is no general wake word. The listening loop waits only for the Welcome home phrase and claps, and is off unless the user turned it on. Release docs must keep the note: "While listening, loud sounds are sent to the speech service to detect the phrase." (Google engine; clap-only sends nothing).
- Welcome home is a fixed routine outside the agent (no model call, no shell strings). Work notes hold folder, branch and commit only; git is read with `--no-optional-locks` and no safe.directory override.
- Background jobs, research, reminders and window watching never take `Api._agent_lock`. Watching (`watch_window`) makes no model call, and its notice says what was seen, never that something finished. Research only reads public pages and writes text: no actions, no link following, no private addresses.
- The input hooks (`live_state.InputWatch`) run only during a task (keyboard only while a window is watched, for Esc twice) and must return at once: a slow hook delays the whole PC's input.
- Clipboard access goes only through `core/live_state.py`; never pywin32's `SetClipboardData` with a str (heap corruption). Match processes with `process_matches` / `is_self_process`, never substrings.

## Tests

- 12 files by area, each with a SECTION INDEX. Put a new test in its area's section; no new test files. Clashing helpers carry a section prefix.
- Tests touch no real desktop, network, input hooks or database. `tests/conftest.py` stubs what would (real methods: `conftest.API_ORIGINALS`).
- Run the safety tests after touching the agent, tools, authority, guard or Welcome home matching: `python -m pytest -q tests/test_confirmations.py tests/test_agent.py tests/test_privacy.py`.
- `tools/repro_*.py`, `soak_tts_streams.py`, `browser_real_check.py` and `vision_compare.py` are REAL checks: only when asked.

## Scenario harness

```bash
python tools/run_scenarios.py --stub --compare --yes             # safe: scripted model, no network, vision off
python tools/live_checks.py --stub                               # the live checklist, faked
python tools/run_scenarios.py --compare --allow-ui-input --yes   # REAL: only when the user asks
```

- A **real** run uses the real backend, sends screenshots to Cohere and types into windows. Close Notepad, Calculator and anything private first, don't touch the mouse or keyboard, and use a normal (not elevated) shell. Message checks also need `--allow-send` and `tools/live_checks.local.json` (gitignored).
- Runs set `MISTAI_UNATTENDED=1`: the guard refuses instead of asking. The harness removes only its own temp folders and processes and never touches Notepad's saved tabs. INFRA = backend or network trouble, not a failure. Skim logs before sharing.

## Gotchas

- `config.configure_comtypes_cache` must run before anything imports pywinauto or pyttsx3 (`core/__init__.py` does it), or a shared Python install crashes at startup.
- Python 3.13 has no `audioop`: `audioop-lts` in requirements.txt and the hidden import in `MistAI.spec` replace it.
- `run_command` starts in the user's home folder, never MistAI's own; a command that changes MistAI's folder is held by the guard.
- Windows 11 Notepad restores unsaved tabs, so a "fresh" Notepad may not be empty.
