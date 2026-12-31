# ============================================================
# CONFIRMATION AUTHORITY
# ============================================================
#
# The agent gate's one decision: whether a model-proposed step asks the user
# first, why (a fixed reason id), now or deferred into the action
# (quick_message's send hooks), and the question shown. AgentLoop builds a
# GateContext per step and asks decide(); the asking itself (Yes/No, retry,
# decline rules) stays in the loop. The destructive guard (core/guard.py)
# stays independent: it re-reads the UI at run time in Executor.run.
#
# Stage 1 of the confirmation redesign: the same decisions as before, moved
# here from agent.py (_requires_confirmation's registry call, the routine
# and [in=] exceptions, _confirm_reason, _gate_label, _send_gate,
# _send_name_state and the guard-wording merge). Tiers come from
# tools.REASON_POLICY ("floor" | "uncertain" | "auth": the user's own words
# may answer it; "judged" is not read anywhere yet). Logs carry fixed labels and ids only.
#
# SECTION INDEX
#   1. GATE CONTEXT AND VERDICT
#   2. REGISTRY CALLS (STAND-IN COMPATIBLE)
#   3. GATE LABEL
#   4. QUICK MESSAGE SEND HOOKS
#   5. LOCAL PAGES
#   6. SECRETS IN OUTGOING TEXT
#   7. DECIDE
# ============================================================

import inspect
import os
from dataclasses import dataclass, field

from . import guard
from . import live_state
from . import spoken
from .config import (hide_outgoing_secrets, outgoing_secrets, send_is_grounded,
                     set_confirm_card)
from .tools import (FILE_WRITE_ACTIONS, OPEN_PAGE_ACTIONS, command_is_mutating,
                    command_start_folder, command_timeout, is_active_page, is_send_chord,
                    local_file_path, normalize_chord, reason_id, reason_tier, write_verdict)


# ============================================================
# GATE CONTEXT AND VERDICT
# ============================================================

@dataclass
class GateContext:
    """One step as the gate sees it. param = what runs; gate_param = what is
    judged (a list number carries its control's name); request = the user
    words placeholder (the loop's task text, as before); submit_kind /
    submit_label = browser_press_key Enter's target; send_mode = the
    ask-before-sending mode (None = read from the Api when needed); gate_kw =
    the registry's keyword arguments (resolve_path, enter_safe,
    dialog_key_safe, untrusted, work_dirs, request, browser_submit)."""
    action: str
    param: str
    gate_param: str
    untrusted: bool = False
    request: str = ""
    submit_kind: object = None
    submit_label: str = ""
    send_mode: object = None
    gate_kw: dict = field(default_factory=dict)
    input_mode: str = "text"
    on_step: object = None
    step: int = 0


@dataclass
class Verdict:
    """The gate's decision. ask_now: ask before running (question, reason_id,
    tier). deferred_hook: quick_message's send state for the action (hook /
    name_hook), else None. offer_remember: the question also offers "Always
    for this person". gate_label: the "[Confirm] asking (...)" label.
    guard_reason: the guard's hold label when the question shown is the
    guard's own (its wording or, for run_command, its warning), else ""."""
    tier: str = ""
    reason_id: str = ""
    ask_now: bool = False
    deferred_hook: object = None
    question: str = ""
    offer_remember: bool = False
    gate_label: str = ""
    guard_reason: str = ""
    card: dict = None          # display parts of a long detail (config CONFIRMATION CARD DATA)
    spoken: object = None      # what the voice says: builds a core/spoken.py SpokenQuestion


# ============================================================
# REGISTRY CALLS (STAND-IN COMPATIBLE)
# ============================================================

# Title: the registry's confirmation decision, with the newer arguments when it takes them
def registry_requires(tools, action, param, untrusted=False, work_dirs=None, request="", **kw):
    """ToolRegistry.requires_confirmation; a stand-in registry with the
    older signature (tests) gets only the arguments it knows."""
    check = tools.requires_confirmation
    try:
        params = inspect.signature(check).parameters
    except (TypeError, ValueError):
        params = {}
    newer = {"untrusted": untrusted, "work_dirs": work_dirs, "request": request}
    if kw.get("browser_submit") is None:
        kw.pop("browser_submit", None)
    elif "browser_submit" not in params and not any(
            p.kind == p.VAR_KEYWORD for p in params.values()):
        # An older registry cannot judge the target: the older rule (asks).
        kw.pop("browser_submit", None)
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        kw.update(newer)
    else:
        kw.update({k: v for k, v in newer.items() if k in params})
    return check(action, param, **kw)


# Title: the fixed reason id for a question the gate asks
def registry_reason(tools, action, param, submit_label, gate_kw):
    """ToolRegistry.confirmation_reason with the gate's own arguments;
    "confirm" for a stand-in registry without it or a failed lookup."""
    get = getattr(tools, "confirmation_reason", None)
    if not callable(get):
        return "confirm"
    try:
        return reason_id(get(action, param, submit_label=submit_label, **gate_kw))
    except Exception:
        return "confirm"


# ============================================================
# GATE LABEL
# ============================================================

# Title: a fixed label for why the gate asks (the newer rules only), or ""
def gate_label(host, action, param, untrusted, request=""):
    """host: the AgentLoop (its _write_path and _work_dirs)."""
    if action == "run_command":
        _secs, command, _asked = command_timeout(param)
        if command_is_mutating(command):
            return ""
        return ("run_command: outside text in this task" if untrusted
                else "run_command: not on the read-only list")
    if action in FILE_WRITE_ACTIONS:
        path = host._write_path(action, param)
        exists = bool(path) and os.path.exists(path)
        reason = write_verdict(path, host._work_dirs() or (), untrusted, exists, request)[1]
        return f"write: {reason}" if reason else ""
    if action == "remember":
        return "remember: outside text in this task"
    if action == "routine":
        return "routine save"
    if action in ("hotkey", "press_key", "browser_press_key") and is_send_chord(param):
        return "send chord"
    return ""


# ============================================================
# QUICK MESSAGE SEND HOOKS
# ============================================================

# Title: the ask-before-sending mode, read from the Api ("always" without one)
def send_mode(api):
    mode_fn = getattr(api, "ask_before_sending_mode", None)
    return mode_fn() if callable(mode_fn) else "always"


# Title: the user's own words a send may rest on
def user_send_words(api):
    """Each thing the user said for this task, judged one by one: the request
    and ask_user answers (Api._user_words; a continued task's text also holds
    the model's summary, so _agent_task is only the fallback). Once the user
    corrected the running task, only their last correction counts: the first
    request may be what they just took back."""
    corrections = getattr(api, "_task_corrections", None)
    if isinstance(corrections, list) and corrections:
        return corrections[-1:]
    words = getattr(api, "_user_words", None)
    return list(words) if isinstance(words, list) and words else [
        getattr(api, "_agent_task", None) or ""]


# Title: quick_message under the ask-before-sending setting: (ask_now, deferred, offer_remember)
def send_gate(host, parameter, input_mode, on_step, step, mode=None):
    """"always" asks up front as before; "never" doesn't ask; "when_unsure"
    doesn't ask for a send already approved in this task, asks up front
    (offering "Always for this person") when the recipient or the message
    are not the user's own words (user_send_words) and
    the person was never approved with that button, and otherwise defers:
    the action asks only if the recipient match was not exact. host: the
    AgentLoop. Logs labels only, never the recipient or the message."""
    from .agent import CONFIRM_RETRY_QUESTION

    api = host.api
    mode = send_mode(api) if mode is None else mode
    if mode == "never":
        print("  [Confirm] skipped (setting)")
        return False, None, False
    if mode != "when_unsure":
        return True, None, False
    if f"quick_message|{parameter}" in host._send_approvals():
        print("  [Confirm] already approved in this task")
        return False, None, False
    grounded = any(send_is_grounded(parameter, w) for w in user_send_words(api))
    print(f"  [Confirm] {'grounded' if grounded else 'not grounded'}")
    remembered = not grounded and host._send_remembered(parameter)
    if not grounded and not remembered:
        return True, None, True
    state = {"asked": False, "verdict": None}

    # Title: the deferred send question, asked inside the action when not exact
    def hook(exact):
        print(f"  [Confirm] {'exact' if exact else 'not exact'}")
        if exact:
            if remembered:
                print("  [Confirm] remembered approval used")
            return True, False
        state["asked"] = True
        question = host._send_question(parameter)
        host._log_ask("send_not_exact")
        verdict = host._ask_confirmation(question, input_mode, offer_remember=True)
        if verdict == "unclear":
            verdict = host._ask_confirmation(CONFIRM_RETRY_QUESTION, input_mode, retry=True,
                                             offer_remember=True)
        if verdict == "yes" and host._remember_requested:
            host._remember_send(parameter)
        state["verdict"] = verdict
        if verdict is not None and on_step:
            on_step(step, "confirm", parameter, question)
        return verdict == "yes", True

    state["hook"] = hook
    return False, state, False


# Title: the deferred state that asks when the open chat's name differs (every send mode)
def send_name_state(host, parameter, input_mode, on_step, step):
    """For quick_message when no "when_unsure" hook runs ("always", "never",
    or a send already approved in this task): its name_hook asks only when
    the open chat's name differs from the requested one, so a merely similar
    name never passes unseen. Outcomes go through the same deferred path as
    send_gate's hook."""
    from .agent import CONFIRM_RETRY_QUESTION

    state = {"asked": False, "verdict": None, "hook": None}

    # Title: the deferred question for a close-but-different open chat name
    def name_hook():
        print("  [Confirm] open chat name differs from the request")
        state["asked"] = True
        question = host._send_question(parameter)
        host._log_ask("send_name_differs")
        verdict = host._ask_confirmation(question, input_mode)
        if verdict == "unclear":
            verdict = host._ask_confirmation(CONFIRM_RETRY_QUESTION, input_mode, retry=True)
        state["verdict"] = verdict
        if verdict is not None and on_step:
            on_step(step, "confirm", parameter, question)
        return verdict == "yes", True

    state["name_hook"] = name_hook
    return state


# ============================================================
# LOCAL PAGES
# ============================================================

# Title: the local page a step opens whose text may come from outside, or ""
def outside_page(host, action, param):
    """The path when open_url / browser_navigate opens a local page file that
    is not known to hold only what Mist wrote itself (Api._page_is_clean);
    fails closed. A file open_url will refuse anyway is not asked about."""
    if action not in OPEN_PAGE_ACTIONS:
        return ""
    api = host.api
    path = local_file_path(param, getattr(api, "_resolve_path_placeholders", None))
    if not path or not (is_active_page(path) or is_active_page(os.path.realpath(path))):
        return ""
    problem = getattr(api, "_local_page_problem", None)
    if action == "open_url" and callable(problem) and problem(path):
        return ""
    clean = getattr(api, "_page_is_clean", None)
    try:
        return "" if callable(clean) and clean(path) is True else path
    except Exception:
        return path


# ============================================================
# SECRETS IN OUTGOING TEXT
# ============================================================
# Text that leaves this PC and holds what looks like a password, key or card
# number always asks, in every sending mode and also when the user gave the
# value themselves. This is the one check for every way out. An action is
# checked unless _STAYS_HERE lists it, so a new action is covered from the
# start. The question names the kind only; the value is never shown, spoken
# or logged.

_SECRET_WORDS = {"private_key": "a private key", "card": "a card number",
                 "password": "a password or key"}
_ADDRESS_ACTIONS = frozenset({"browser_navigate", "browser_open", "open_url"})
_SEARCH_ACTIONS = frozenset({"browser_search", "resolve_video"})
# The parameter is used on this PC only: a file, a window or control to find,
# Mist's own memory, the clipboard (pasting it is checked).
_STAYS_HERE = frozenset({
    "write_file", "patch_json", "patch_file", "save_file_as", "inspect_file", "find_file",
    "move_files", "copy_files", "organize_desktop", "open_project_in_vscode",
    "screenshot", "mss_screenshot", "remember", "recall", "remind_me", "watch_window", "routine",
    "set_clipboard", "switch_app", "window_activate", "window_close", "window_maximize",
    "window_minimize", "uia_click", "ui_elements", "uia_find_input", "click_on_text",
    "click_nth", "click_coords", "browser_click", "browser_elements", "browser_get_text",
    "describe_action", "ask_user", "done"})
_KEY_PRESSES = frozenset({"hotkey", "press_key", "browser_press_key"})
_PASTE_CHORDS = frozenset({"ctrl+v", "ctrl+shift+v", "shift+insert", "ctrl+alt+v",
                           "ctrl+shift+alt+v"})


# Title: whether typing stays in an app on this PC (Notepad and the like)
def _typing_stays_here(host):
    safe = getattr(host.api, "enter_target_is_safe", None)
    return bool(callable(safe) and safe())


# Title: the kinds of secret a step would send out
def outgoing_secret_kinds(host, action, param):
    """[] when nothing leaves or nothing looks secret; ["unread"] for a paste
    whose clipboard could not be read."""
    if action in _STAYS_HERE:
        return []
    text = str(param or "")
    if action in _KEY_PRESSES:
        if normalize_chord(text) not in _PASTE_CHORDS:
            return []
        if action != "browser_press_key" and _typing_stays_here(host):
            return []
        text = live_state.read_text()
        if text is None:
            return ["unread"]
    elif action == "browser_fill":
        text = text.split("|", 1)[-1]
    kinds = sorted({kind for kind, _value in outgoing_secrets(
        text, named=action not in _ADDRESS_ACTIONS)})
    if kinds and action in ("type_text", "type_search") and _typing_stays_here(host):
        return []
    return kinds


# Title: the question for them
def secret_question(action, param, kinds):
    where = ("a web address or search" if action in _ADDRESS_ACTIONS | _SEARCH_ACTIONS
             else "web searches" if action == "research"
             else "a web page" if action in ("browser_fill", "browser_press_key")
             else "a command" if action == "run_command"
             else "the window in front" if action in ("type_text", "type_search", "hotkey",
                                                      "press_key")
             else "something outside MistAI")
    if kinds == ["unread"]:
        return ("The clipboard could not be checked for passwords and card numbers. "
                f"Paste it into {where} anyway?")
    what = " and ".join(dict.fromkeys(_SECRET_WORDS.get(k, "an access key") for k in kinds))
    if action == "quick_message":
        parts = [p.strip() for p in str(param).split("|", 2)]
        to = f" to {parts[1]} on {parts[0]}" if len(parts) == 3 else ""
        to = "" if outgoing_secrets(to) else to
        return f"The message{to} looks like it contains {what}. Send it anyway?"
    return f"This would put what looks like {what} into {where}. Proceed?"


# Title: the question for a command that holds one: the usual one, value hidden
def _secret_command_verdict(ctx, host, kinds):
    """The command stays readable (what it does, its folder, the guard's own
    warning), so the yes is for the command and not only for the secret."""
    action, shown = ctx.action, hide_outgoing_secrets(ctx.param)
    warning = secret_question(action, shown, kinds).replace(" Proceed?", "")
    guard_reason = ""
    held = guard.preview(host.api, action, ctx.param)
    if held.verdict == "confirm" and held.question:
        own = held.warning or f"Warning: this would {held.what}."
        warning = f"{hide_outgoing_secrets(own)} {warning}"
        guard_reason = held.reason
    question = f"{warning}\n{host._confirmation_question(action, shown, request=ctx.request)}"
    card_of = getattr(host, "_confirmation_card", None)
    card = card_of(action, shown, request=ctx.request) if callable(card_of) else None
    if card:
        card["warning"] = f"{warning} {card['warning']}".strip()
    what = " and ".join(dict.fromkeys(_SECRET_WORDS.get(k, "an access key") for k in kinds))
    return Verdict(tier=reason_tier("secret_outgoing"), reason_id="secret_outgoing",
                   ask_now=True, question=question, guard_reason=guard_reason, card=card,
                   spoken=lambda: spoken.command(ctx.param, untrusted=ctx.untrusted,
                                                 hold=held if guard_reason else None,
                                                 secret=what))


# ============================================================
# DECIDE
# ============================================================

# Title: the gate's decision for one step (no question is asked here)
def decide(ctx, host):
    """ctx: GateContext; host: the AgentLoop (its api, registry shim,
    routine preview, question wording and send helpers). Same order, calls
    and log lines as the gate had in agent.py."""
    action, param, gate_param = ctx.action, ctx.param, ctx.gate_param
    if action in ("done", "ask_user"):
        return Verdict()
    api = host.api
    page = outside_page(host, action, param)
    if page:
        return Verdict(tier=reason_tier("open_outside_page"), reason_id="open_outside_page",
                       ask_now=True, question=host._open_page_question(page),
                       spoken=lambda: spoken.open_page(page))
    secrets = outgoing_secret_kinds(host, action, param)
    if secrets:
        print(f"  [Confirm] asking (secret in outgoing text: {', '.join(secrets)})")
        if action == "run_command":
            return _secret_command_verdict(ctx, host, secrets)
        return Verdict(tier=reason_tier("secret_outgoing"), reason_id="secret_outgoing",
                       ask_now=True, question=secret_question(action, param, secrets),
                       spoken=lambda: spoken.secret(action, param, secret_question, secrets),
                       deferred_hook=(host._send_name_state(param, ctx.input_mode, ctx.on_step,
                                                            ctx.step)
                                      if action == "quick_message" else None))
    needs = host._requires_confirmation(action, gate_param, **ctx.gate_kw)
    if needs and action == "routine" and not host._routine_preview(param):
        # A save the action itself would refuse (format, clash...): nothing
        # to confirm; the refusal says why.
        needs = False
    if needs and action == "run_command" and command_start_folder(
            param, api._resolve_path_placeholders)[1]:
        # The [in=] folder does not exist: the action runs nothing and says
        # so, so there is nothing to ask about.
        needs = False
    label = host._gate_label(action, param, ctx.untrusted, ctx.request) if needs else ""
    reason = host._confirm_reason(action, gate_param, ctx.submit_label, ctx.gate_kw) if needs else ""
    if needs and reason_tier(reason) == "auth" and host._user_asked_for_file(action, param):
        # The user's own words ask for this very new file, so outside text in
        # the task does not make it a page's idea.
        print("  [Confirm] not asked: the user asked for this new file")
        needs, label, reason = False, "", ""
    if label:
        print(f"  [Confirm] asking ({label})")
    # quick_message only: the ask-before-sending setting may skip the
    # question or move it into the action (deferred), where the exactness
    # of the recipient match is known.
    deferred, offer_remember = None, False
    if needs and action == "quick_message":
        extra = {} if ctx.send_mode is None else {"mode": ctx.send_mode}
        needs, deferred, offer_remember = host._send_gate(param, ctx.input_mode, ctx.on_step,
                                                          ctx.step, **extra)
    if action == "quick_message" and deferred is None:
        # Any mode: a close-but-different chat name is shown and asked.
        deferred = host._send_name_state(param, ctx.input_mode, ctx.on_step, ctx.step)
    if not needs:
        return Verdict(reason_id=reason, deferred_hook=deferred, gate_label=label)
    question = host._confirmation_question(action, gate_param, request=ctx.request)
    card_of = getattr(host, "_confirmation_card", None)
    card = card_of(action, gate_param, request=ctx.request) if callable(card_of) else None
    guard_reason = ""
    say_of = getattr(host, "_spoken_question", None)
    say = ((lambda: say_of(action, gate_param, request=ctx.request)) if callable(say_of)
           else None)
    # The destructive guard's own wording ("Delete 'x' and its contents?")
    # when it would hold this step too: one question. For run_command its
    # warning goes above the card, which keeps the command and the folder.
    held = guard.preview(api, action, param)
    if held.verdict == "confirm" and held.question:
        if action == "run_command":
            warning = held.warning or f"Warning: this would {held.what}."
            question = f"{warning}\n{question}"
            if card:
                card["warning"] = f"{warning} {card['warning']}".strip()
        else:
            question = held.question
            card = guard.hold_card(action, param, held, api)
        guard_reason = held.reason
        say = lambda: spoken.for_hold(action, param, held)       # noqa: E731
    return Verdict(tier=reason_tier(reason), reason_id=reason, ask_now=True,
                   deferred_hook=deferred, question=question,
                   offer_remember=offer_remember, gate_label=label,
                   guard_reason=guard_reason, card=card, spoken=say)
