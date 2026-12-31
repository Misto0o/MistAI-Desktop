# MistAI Desktop

MistAI is a voice and text assistant for Windows 10/11 (64-bit) that does
things on your computer: it opens and switches apps, types and clicks in
them, runs PowerShell commands, reads and edits files, and drives its own
browser. You type a request or press **Talk**, and a language model plans
the work one step at a time while MistAI carries out each step and checks
the result.

It is a personal project in active development, not a finished product.
Read [Limits](#limits) before trusting it with anything important.

## What it can do

- **Answer and chat.** Small talk and general questions get a direct spoken
  reply; anything about your computer or the web goes to the agent.
- **Use your apps.** Open or switch to an app, type into it, press keys,
  click controls through the Windows accessibility tree (UI Automation),
  with OCR and screen vision as fallbacks.
- **Run commands and handle files.** PowerShell commands, find files,
  inspect, write and patch files (an existing file is never replaced
  without asking).
- **Browse.** A separate Firefox profile driven through Playwright: search
  (DuckDuckGo), open pages, read their text, click and fill forms by the
  page's real structure.
- **Send messages.** `quick_message` opens a chat app's quick switcher,
  checks the recipient's name on screen twice, and asks before sending
  (configurable).
- **Longer tasks.** A goal with several deliverables is split into phases;
  progress is saved, so "Mist, resume <name>" continues after a stop or a
  crash. A task that stopped part-way is kept for a day: "continue" or "pick
  up where we left off" carries on, even after a restart.
- **Screen questions.** "What's on my screen?" or "what does this window
  say?" is answered with one extra call: the window's own text when it is
  enough, else one screenshot read. Anything that also asks Mist to do
  something ("...and close it") goes to the agent as a normal task.
- **Never-read apps.** Settings > Privacy & Data > Never-read apps lists apps
  (by process name, up to 30; empty by default) whose windows Mist never
  reads or screenshots, for questions and tasks alike.
- **Never-read websites.** Settings > Privacy & Data > Never-read websites
  lists sites (a domain or a pasted link, up to 30; empty by default). While
  Mist's own browser is on one of them (the site or a subdomain), Mist can
  open it and move around, but never reads, lists or screenshots the page:
  it says "I can open it but not see it; you take it from here."
- **Follow-ups.** Mist keeps its last answer and the items it listed for 15
  minutes (in memory only), so "make it shorter" or "open the second one"
  work.
- **Welcome home.** Your phrase (typed, said, or a double clap) runs a
  fixed routine outside the agent: a greeting, then your open list in order
  (by default your last VS Code project; you can add apps, folders and
  http/https websites, up to five) and a recap of your work notes, pending
  reminders and unfinished task (each can be turned off). It never opens
  anything that is not on the list; an item that fails gets a "Couldn't
  open ..." line and the rest still open.
- **Routines.** "Remember this as a routine called focus mode" saves your
  recent requests as plain-language steps with trigger phrases; saying a
  trigger runs them as a normal task. Mist re-plans each run and still asks
  before sending, deleting or pressing Enter in risky places. Routines are
  kept on this PC (Settings > Assistant lists and deletes them). To rename
  one, ask Mist to save it under the new name, then delete the old one there.
- **Daily briefing (optional, off by default).** The first launch of the
  day shows a short summary built on this PC from your reminders, an
  unfinished task, paused tasks and Welcome home's work notes; nothing is
  sent.
- **Floating orb and task panels (optional).** A small always-on-top orb
  shows whether Mist is listening, thinking or speaking, and can be held to
  talk. It flies next to the window Mist is working in and points at what it
  is about to click; "Task panels" shows the steps and the answer in a spot
  chosen for each task, out of the way; "Subtitles" shows the words Mist
  says, following "How much Mist speaks" (nothing at Quiet). All are off by
  default.
- **One message per task in the chat.** While a task runs, its message shows
  a live status line ("Typing · step 3"); when it ends, a "N steps" chip
  (click it for the step list) and the answer. Questions show once, in their
  own bubble. Mist still minimizes itself while it works.

## Limits

- **Windows only.** It depends on Win32 APIs, UI Automation and pywin32.
- **Needs the network.** Every model call goes to the MistAI backend
  (`mist-ai.fly.dev` / `api.mistai.org`); screen vision sends screenshots to
  Cohere. Speech recognition runs on your PC by default (faster-whisper
  base.en); Google's web API is used only if you pick it in Settings > Speech.
  Offline, it only says it can't reach the server.
- **It takes over the desktop while it works.** MistAI minimizes itself and
  types and clicks in the window in front. Don't use the mouse or keyboard
  during a task.
- **It can be wrong.** Vision can misread the screen, clicks can land on the
  wrong control, and the model can misunderstand. The safety gates below
  catch the irreversible cases; they don't make every step correct.
- **Never-read apps are whole apps; never-read websites are Mist's browser
  only.** A website is checked by its address only in Mist's own browser;
  your own browser (Firefox, Chrome, Edge) can only be kept out by listing
  the whole browser as an app. On a never-read site Mist won't click links
  or fill forms (finding them would mean reading the page). Mist can still
  type into a never-read app or site when
  you ask, but can't check what happened (it says so), and clicks there work
  by coordinates only. The safety check for delete/discard dialogs still
  reads their button names on this PC; they are never sent, saved or logged.
  Text you copy from such an app to the clipboard is not covered.
- **Sites that detect automation** (Google, YouTube) may reject its browser
  session; logging in once by hand in MistAI's browser window usually
  persists.
- Push-to-talk (the Talk button, the orb or Alt+M) and "Listen for Welcome
  home" depend on microphone quality and the speech engine, which hears
  English only on your PC and can misspell unusual names. "Listen for Welcome
  home" is opt-in, waits only for its phrase and double claps, and turns
  itself off after the greeting.
- **"Hey Mist" (Beta, off by default)**, in Settings > Speech, keeps the
  microphone open and starts one listen, like Alt+M. The wake word is
  recognized on your PC and nothing is saved; the request after it goes to the
  speech engine you chose. It rests while Mist talks or works on a task, and
  similar words ("Hey Miss") can wake it.

## Safety model

- **You stay in charge.** Press Esc twice to stop a running task. Press Alt+M
  (or Talk) during a task to correct it or say "stop". If you use the mouse or
  keyboard, Mist pauses before its next step that needs them, until you say or
  type "continue". Work in Mist's own browser and background commands goes on,
  unless you click, scroll or type in that browser yourself.
- **Confirmations.** Deleting, overwriting an existing file, a mutating
  shell command, sending a message, raw-coordinate clicks, clicks on
  controls such as Send/Delete/Buy, and pressing Enter outside a known safe
  app all stop and ask. The question appears with Yes/No buttons (and is
  spoken in voice mode). An unclear answer is asked once more, then the
  step is skipped: it fails closed.
- **Input goes only where intended.** Typing and keys go to the app the
  current phase opened or switched to; if that app is not in front, nothing
  is sent. Nothing is ever typed into a terminal or into MistAI itself.
- **Secrets.** Command output that touches `.env`, keys or certificates is
  withheld from the model; with the outbound scrub on (default) tokens and
  card numbers are redacted before anything leaves the machine. The guard
  is pattern-based and not airtight.
- **Untrusted text.** Text read from web pages, files, the screen and
  command output is marked as data; instruction-like wording in it gets an
  explicit note so the model does not follow it.
- **Routines are not pre-approved.** A routine's steps go to the model
  like any request when it runs, and every confirmation, the Enter rules
  and the destructive guard apply on every run. Saving refuses trigger
  phrases that clash with Welcome home, "continue", stop words or another
  routine, and steps with instruction-like wording from outside.
- **Logs are content-free** unless `MISTAI_VERBOSE_LOGS=1` (ignored in
  built apps): no typed text, window titles, paths or answers.
- **Screen reading and never-read apps.** When you ask what's on your
  screen, Mist reads the window's text or sends a screenshot to its vision
  service (Cohere). Apps on your never-read list are blacked out of every
  screenshot and are never read, by questions or by tasks. Mist can still
  type into them when you ask it to, but cannot check what happened. Sites
  on your never-read websites list are blacked out and never read while
  Mist's own browser shows them; their addresses appear in prompts, the
  audit trail and follow-ups only as "[never-read site: <host>]". A website
  in your own browser can only be excluded by listing the whole browser.

## Setup

```bash
pip install -r requirements.txt
python -m playwright install firefox
```

Create a `.env` file next to `assistant.py` with `MISTAI_API_KEY=...` and
`COHERE_API_KEY=...` (or enter the MistAI key in Settings). Then:

```bash
python assistant.py
```

Settings (the gear) is one window with seven categories (General,
Assistant, Voice & Listening, Welcome Home, Browser, Privacy & Data, About &
Advanced) and a
search box. It holds every setting: the floating orb, task panels and
subtitles, "Ask before sending" (on by default), facts about you, listening,
claps, Welcome home's phrase, open list and recap, how much Mist speaks (Quiet / Brief / Normal / Full; full answers
always appear on screen), the Talk shortcut, browser sign-ins (Mist's own
browser; sign-ins can be copied from Firefox, or made once inside Mist's
browser), run logs and the API key. The model is
always Nova, with Flux as the automatic fallback.

Release build (CI does this on a `v*` tag; output `dist/MistAI.exe`):

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = "0"; python -m PyInstaller MistAI.spec --clean --noconfirm
```

## How it works

```
UI (pywebview, ui/html.py) ──► Api.ask_mistai (core/api.py)
        │
        ├─ stop / resume / filler replies
        ├─ conversation router (core/planner.py): chat reply, or ...
        ▼
  PlanRunner (core/planner.py)      one phase for simple goals, else a small DAG
        ▼
  AgentLoop (core/agent.py)         per step: screen context ► model ► one action
        │                           (or a short batch of input steps) ► guards ► ...
        ▼
  Executor (core/executor.py)       run ► settle ► verify ► confidence ► fallback
        ▼
  Api._exec_sync ► _act_* handlers  apps, input, files, commands, browser, messages
```

## Tests

```bash
python -m pytest -q                                   # ~4600 tests, no desktop or network
python -m compileall -q core ui tools assistant.py
python tools/live_checks.py --stub                    # end-to-end checks, scripted model
python tools/run_scenarios.py --stub --compare --yes  # scripted scenarios in three vision modes
```

The tests replace sleeps, threads, the backend and Windows calls with
fakes. `run_scenarios.py` and `live_checks.py` without `--stub` use the real
backend and the real desktop; run them only on a machine where that is
fine, with private windows closed. A run that fails only because the
backend or network was down is reported as INFRA, not FAIL.

## License

See [LICENSE](LICENSE).
