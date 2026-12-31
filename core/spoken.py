# ============================================================
# SPOKEN PERMISSION QUESTIONS
# ============================================================
#
# What Mist SAYS for a confirmation. The question on screen (and its card)
# holds the whole detail; the voice says the kind of action, what it could do
# (delete, overwrite, send, buy, close...), who a message goes to, and that
# the details are on screen. Commands, code, paths and links are never read.
#
# Each question is built from the step's action and its known effects, never
# by shortening the question text. It travels beside the question string like
# the confirmation card (config CONFIRMATION CARD DATA) and is used only for
# that very question. Whether to ask, the box and the answers are unchanged.
#
# Two forms: ``shown`` for a visible box, ``unseen`` when no box can be seen
# (it then says enough to decide). Never logged.
#
# SECTION INDEX
#   1. THE TWO FORMS
#   2. SAFE WORDS FOR NAMES AND TEXT
#   3. WHAT A STEP COULD DO
#   4. QUESTIONS PER KIND OF ACTION
#   5. GUARD HOLDS
#   6. ATTACH AND TAKE
# ============================================================

import os
import re
from dataclasses import dataclass

from .config import _RISK_EFFECTS, is_safe_control, outgoing_secrets
from .tools import (FILE_WRITE_ACTIONS, _ARG_MUTATING_RX, _DOTNET_IO_RX, _FS_MUTATOR_RX,
                    _HARMLESS_PREFIXED, _MUTATING_EXTRA_TOKENS, _MUTATING_PREFIXES,
                    _MUTATING_VERB_SET, _SCRIPT_DELETE_RX, GIT_DESTRUCTIVE_RX,
                    RUN_COMMAND_TIMEOUT_S, _command_tokens, _outside_quotes,
                    command_is_mutating, command_purposes, command_timeout, describe_command,
                    is_send_chord, normalize_chord)
from .tts import clean_for_speech, speakable

NAME_WORDS = 8            # a contact, window, file or button name
TEXT_WORDS = 40           # a message or fact, read out only when no box is visible
# A command switch or code symbols: this is code, whatever the text around it.
_SWITCH_RX = re.compile(r"(?:^|\s)--?[A-Za-z]")
_CODE_RX = re.compile(_SWITCH_RX.pattern + r"|[{}|<>=\\`]|\w\([^)]*\)")
OUTSIDE_NOTE = "This task has read text from outside, so I'm checking first."


# ============================================================
# THE TWO FORMS
# ============================================================

@dataclass(frozen=True)
class SpokenQuestion:
    shown: str             # a box with the details is visible
    unseen: str            # no box is visible


# Title: text as a sentence (one full stop)
def _sentence(text):
    text = " ".join(str(text or "").split()).rstrip(".")
    return f"{text}." if text else ""


# Title: "I need to <act>." in both forms
def _need(act, ask="Go ahead?", detail="", notes=()):
    """detail: added to the sentence, notes: whole sentences; both only when
    no box is visible."""
    said = [_sentence(f"I need to {act}{detail}")] + [_sentence(n) for n in notes if n]
    return SpokenQuestion(f"{_sentence(f'I need to {act}')} Check the screen. {ask}",
                          f"{' '.join(said)} I can't show it on screen. {ask}")


# ============================================================
# SAFE WORDS FOR NAMES AND TEXT
# ============================================================

# Title: a short name that may be spoken, or "" (a secret, or nothing sayable)
def _name(text, words=NAME_WORDS):
    text = " ".join(str(text or "").split())
    if outgoing_secrets(text) or _SWITCH_RX.search(text):
        return ""
    said = clean_for_speech(speakable(text)).split()
    return " ".join(said[:words]) + (" and so on" if len(said) > words else "")


# Title: the last part of a path as a name, never the path
def _file(path):
    path = str(path or "").strip().strip("\"'").rstrip("\\/")
    return _name(re.split(r"[\\/]", path)[-1])


# Title: ' in the folder X' for a path's folder, or ""
def _in_folder(folder):
    name = _file(folder)
    return f" in the folder {name}" if name else ""


# Title: a message or fact to read out, and whether some of it was left out
def _read_out(text):
    plain = " ".join(str(text or "").split())
    said = clean_for_speech(speakable(text))
    if outgoing_secrets(plain) or _CODE_RX.search(speakable(plain)):
        return "", True
    words = said.split()
    return " ".join(words[:TEXT_WORDS]), said != plain or len(words) > TEXT_WORDS


# Title: the sentences that read a text out when no box is visible
def _text_notes(lead, text):
    said, partial = _read_out(text)
    return [f"{lead}: {said}" if said else "",
            "Some of it can't be read aloud" if partial else ""]


# ============================================================
# WHAT A STEP COULD DO
# ============================================================
# Kinds, in the order they are said. Commands are judged with the gate's and
# the guard's own verb tables. A command that changes things, or runs code,
# without a kind of its own gets all of CATCH_ALL: never less than it may do.

KINDS = ("delete", "overwrite", "send", "buy", "move", "close", "change", "submit")
CATCH_ALL = ("delete", "overwrite", "change")
_OVERWRITE_WORD_RX = re.compile(r"\b(?:overwrit\w*|replac\w*)\b", re.I)
_MOVE_TOKENS = frozenset({"move-item", "mi", "move", "mv", "rename-item", "rni", "ren"})
_CLOSE_RX = re.compile(r"(?<![\w-])(?:(?:stop|restart|suspend|close)-[a-z]+|kill|taskkill|spps"
                       r"|shutdown|logoff)(?![\w-])|\.(?:kill|closemainwindow|terminate)\s*\(", re.I)
_SEND_RX = re.compile(r"(?<![\w-])(?:push|upload|send-[a-z]+)(?![\w-])", re.I)
_PURPOSE_KINDS = {"send or fetch data over the web": "send", "write to a file": "overwrite"}
_OPAQUE_PURPOSES = frozenset({"run a hidden (encoded) command", "run code", "run a script"})


# Title: the kinds named by a button, a dialog or a question
def word_kinds(text):
    """config RISKY CONTROLS, all of them and not only the first."""
    text = str(text or "")
    rest = _OVERWRITE_WORD_RX.sub(" ", text)
    kinds = {kind for (rx, _effect), kind in zip(_RISK_EFFECTS, ("delete", "send", "buy"))
             if rx.search(rest)}
    return kinds | ({"overwrite"} if rest != text else set())


# Title: the kinds of a shell command, quoted and nested parts included
def command_kinds(command):
    from .guard import _DELETE_VERB_RX

    raw = str(command or "")
    tokens = list(_command_tokens(raw))
    kinds = word_kinds(" ".join(tokens))
    purposes = command_purposes(raw)
    kinds |= {_PURPOSE_KINDS[p] for p in purposes if p in _PURPOSE_KINDS}
    for tok in tokens:
        if tok in _MOVE_TOKENS:
            kinds.add("move")
        elif _CLOSE_RX.fullmatch(tok):
            kinds.add("close")
        elif _DELETE_VERB_RX.fullmatch(tok) or (
                tok.startswith(_MUTATING_PREFIXES) and tok not in _HARMLESS_PREFIXED):
            kinds.add("delete")
        elif tok in _MUTATING_VERB_SET or tok in _MUTATING_EXTRA_TOKENS:
            kinds.add("overwrite")
    if (GIT_DESTRUCTIVE_RX.search(raw) or _SCRIPT_DELETE_RX.search(raw)
            or _FS_MUTATOR_RX.search(raw) or re.search(r"/(?:mir|purge)\b", raw, re.I)):
        kinds.add("delete")
    if _CLOSE_RX.search(raw):
        kinds.add("close")
    if _SEND_RX.search(raw):
        kinds.add("send")
    if not kinds & {"delete", "overwrite"} and (
            ">" in _outside_quotes(raw) or _ARG_MUTATING_RX.search(raw)
            or _DOTNET_IO_RX.search(raw)):
        kinds.add("overwrite")
    if not kinds and (command_is_mutating(raw) or _OPAQUE_PURPOSES & set(purposes)):
        kinds.update(CATCH_ALL)
    return kinds


# Title: "delete, overwrite or send" for a set of kinds
def _verbs(kinds):
    said = [k for k in KINDS if k in kinds]
    return said[0] if len(said) == 1 else f"{', '.join(said[:-1])} or {said[-1]}" if said else ""


# Title: " that may delete something", or ""
def _may(kinds, link=" that", forever=False):
    return f"{link} may {'permanently ' if forever else ''}{_verbs(kinds)} something" if kinds else ""


# ============================================================
# QUESTIONS PER KIND OF ACTION
# ============================================================

# Title: a message, always with who it goes to
def message(param, open_chat=""):
    parts = [p.strip() for p in str(param or "").split("|", 2)]
    app, contact, text = (parts + ["", "", ""])[:3] if len(parts) == 3 else ("", "", "")
    who = _name(contact) or "someone whose name I can't read out"
    where = f" on {_name(app)}" if _name(app) else ""
    notes = _text_notes("It says", text)
    if open_chat:
        seen = _name(open_chat) or "a different name"
        first = _sentence(f"You said {who}, but the open chat is {seen}")
        ask = "Send the message there?"
        body = " ".join(_sentence(n) for n in notes if n)
        return SpokenQuestion(f"{first} Check the screen. {ask}",
                              f"{first} {body} I can't show it on screen. {ask}")
    return _need(f"send a message to {who}{where}", "Send it?", notes=notes)


# Title: a shell command: its kind and effects, never its text
def command(param, untrusted=False, folder="", hold=None, secret=""):
    """hold: the guard's Decision when it holds this command too; secret: what
    looks secret in it."""
    secs, text, _asked = command_timeout(param)
    kinds, place = command_kinds(text), _place(hold)
    if hold is not None:
        kinds = kinds | _hold_kinds(hold)
    act = f"run a PowerShell command{_may(kinds)}{place[0]}"
    if secret:
        act += f"{' and' if kinds else ' that'} seems to contain {secret}"
    purpose = describe_command(text)
    notes = [f"It looks like it would {purpose}" if purpose != describe_command("")
             else "I can't tell you more about what it does",
             f"It touches the folder {place[1]}" if place[1]
             else f"It runs in the folder {_file(folder)}" if _file(folder) else "",
             f"It may run for up to {secs} seconds" if secs > RUN_COMMAND_TIMEOUT_S else "",
             OUTSIDE_NOTE if untrusted else ""]
    return _need(act, notes=notes)


# Title: a file write: new, changed or overwritten, and why it asks
def file_write(action, path, exists, reason="", untrusted=False):
    act = ("create a new file" if not exists
           else "overwrite a file" if action in ("write_file", "save_file_as")
           else "overwrite part of a file")
    why = {"startup": "that runs when Windows starts", "system": "in a Windows system folder",
           "executable": "that can run code", "disguised": "with a misleading name",
           "outside": "outside your usual folders"}.get(reason, "")
    name = _file(path)
    return _need(f"{act}{' ' + why if why else ''}",
                 detail=(f", called {name}" if name else "") + _in_folder(
                     os.path.dirname(str(path or "").strip().strip("\"'"))),
                 notes=[OUTSIDE_NOTE if untrusted else ""])


# Title: a key press or typing that ends in Enter, with the window it goes to
def keys(action, param, window=""):
    chord = normalize_chord(param) if action != "type_search" else "enter"
    pressed = chord.split("+")
    title = _name(window)
    place = f" in {title}" if title else ""
    if action != "type_search" and is_send_chord(param):
        return _need(f"press keys{place} that may send something", "Send it?")
    if "enter" in pressed:
        # In a page, Enter may also be an order button.
        kinds = {"send", "submit"} | ({"buy"} if action.startswith("browser_") else set())
        typed = action == "type_search"
        return _need(f"{'type text and ' if typed else ''}press Enter{place}"
                     f"{_may(kinds, ', which')}",
                     notes=_text_notes("The text is", param) if typed else ())
    if "delete" in pressed:
        gone = _may({"delete"}, ", which", forever="shift" in pressed)
        return _need(f"press Delete{place}{gone}")
    return _need(f"press keys that may close a window or tab{place}")


# Title: a click on a named control
def click(target, window="", kinds=None):
    if kinds is None:
        kinds = set() if is_safe_control(target) else word_kinds(target) or {"submit"}
    name, title = _name(target), _name(window)
    return _need(f"click something{_may(kinds)}",
                 detail=(f", called {name}" if name else "") + (f", in {title}" if title else ""))


# Title: the spoken question for one step the agent's gate asks about
def for_step(action, param, window="", untrusted=False, folder="", path="", exists=False,
             reason="", routine=None):
    """param: what is judged (a list number carries its control's name)."""
    if action == "quick_message":
        return message(param)
    if action == "run_command":
        return command(param, untrusted=untrusted, folder=folder)
    if action in FILE_WRITE_ACTIONS:
        return file_write(action, path, exists, reason, untrusted)
    if action in ("hotkey", "press_key", "browser_press_key", "type_search"):
        return keys(action, param, window)
    if action == "window_close":
        return _need(f"close {_name(param) or 'a window'}")
    if action == "click_coords":
        return _need("click a spot on the screen, and I can't tell what it does")
    if action == "remember":
        return _need("save a fact about you", notes=_text_notes("The fact is", param)
                     + [OUTSIDE_NOTE if untrusted else ""])
    if action == "routine":
        got = routine or {}
        name, steps = _name(got.get("name", "")), int(got.get("steps") or 0)
        act = "overwrite a saved routine" if got.get("exists") else "save a routine"
        return _need(act + (f" called {name}" if name else ""),
                     notes=[f"It has {steps} step{'' if steps == 1 else 's'}"]
                     + _text_notes("The first is", got.get("first", ""))
                     + [OUTSIDE_NOTE if untrusted else ""])
    if "click" in action:
        return click(str(param or "").split("|", 1)[0], window)
    # Any other action: its own name says the kind (move_files -> "move files").
    fields = [_file(p) for p in re.split(r"\|+", str(param or "")) if p.strip()][:2]
    target = " to ".join(f for f in fields if f)
    return _need(f"{action.replace('_', ' ')}, which can't easily be undone",
                 notes=[f"This is for {target}" if target else ""])


# Title: opening a local page that may hold outside text
def open_page(path):
    name = _file(path)
    return _need("open a page file that may run content from outside",
                 detail=f", called {name}" if name else "")


# Title: a secret about to leave this PC (never the value)
def secret(action, param, question_for, kinds):
    """question_for: authority.secret_question, which names the kind only; a
    message's app and contact are made speakable first."""
    if action == "quick_message":
        parts = [p.strip() for p in str(param or "").split("|", 2)]
        if len(parts) == 3:
            who = _name(parts[1]) or "someone whose name I can't read out"
            param = f"{_name(parts[0]) or 'an app'}|{who}|x"
    said = question_for(action, param, kinds)
    return SpokenQuestion(said, said)


# Title: going on after a failed phase (its name and error stay on screen)
def plan_continue():
    said = "One part of the task failed. Continue with the other parts?"
    return SpokenQuestion(said, said)


# ============================================================
# GUARD HOLDS
# ============================================================

# Title: the kinds a guard hold is about
def _hold_kinds(d):
    kinds = word_kinds(f"{d.control} {d.what}")
    first = str(d.what or "").replace("permanently ", "").split(" ", 1)[0]
    if first in ("move", "change"):
        kinds.add(first)
    if not kinds:
        # A confirm-like button; every other hold is about losing something.
        kinds = {"submit"} if d.reason in ("destructive control", "destructive control focused",
                                           "destructive dialog button") else {"delete"}
    return kinds


# Title: (" in a protected location", its folder's name) of a hold
def _place(d):
    if d is None:
        return "", ""
    if d.reason == "mistai folder":
        return " in MistAI's own folder", _file(d.protected)
    if d.protected:
        return " in a protected location", _file(d.protected)
    return (" in a folder I can't work out" if d.reason == "unknown folder" else ""), ""


# Title: the spoken question for a step the destructive guard holds
def for_hold(action, param, d, folder="", again=False):
    """again: the second ask for a protected location."""
    place, where = _place(d)
    kinds = _hold_kinds(d)
    if again:
        if action == "run_command":
            kinds = kinds | (command_kinds(command_timeout(param)[1]) - {"change"})
        first = f"To be sure, this may {_verbs(kinds)} something{place}"
        named = f", the folder {where}" if where else ""
        return SpokenQuestion(f"{_sentence(first)} Check the screen. Still go ahead?",
                              f"{_sentence(first + named)} I can't show it on screen. "
                              "Still go ahead?")
    if action == "run_command":
        return command(param, folder=folder, hold=d)
    act = ("click something" if "click" in action
           else "overwrite a file" if action in FILE_WRITE_ACTIONS
           else "move files" if action == "move_files"
           else "type something" if action.startswith("type_") else "press a key")
    if action not in FILE_WRITE_ACTIONS and action != "move_files":
        act += _may(kinds, forever=str(d.what or "").startswith("permanently"))
    if action == "move_files":
        place = place.replace(" in ", " out of ", 1)
    control, title = _name(d.control), _name(d.window)
    name = _file(str(param or "").split("|", 1)[0]) if action in FILE_WRITE_ACTIONS else ""
    detail = (f", called {name}" if name else "") + (f", the folder {where}" if where else "")
    detail += (f", on {control}" if control else "") + (f", in {title}" if title and title != control else "")
    return _need(f"{act}{place}", detail=detail)


# ============================================================
# ATTACH AND TAKE
# ============================================================

# Title: attach the spoken form to the question about to be asked
def set_spoken_question(api, question, build):
    """build: a SpokenQuestion, None, or a function returning one. A failure
    only means the general line of spoken_line()."""
    try:
        said = build() if callable(build) else build
    except Exception as e:
        print(f"[Confirm] spoken question not built ({type(e).__name__})")
        said = None
    try:
        api._spoken_question = (question, said) if said else None
    except Exception:
        pass


# Title: the spoken form attached to this very question, taken once
def take_spoken_question(api, question):
    pending = getattr(api, "_spoken_question", None)
    if not pending:
        return None
    set_spoken_question(api, question, None)
    return pending[1] if pending[0] == question else None


# Title: what to say for a question
def spoken_line(question, said, visible):
    """Without a spoken form: a short plain question as it is ("Sorry, yes or
    no?"), else a general line that still names the risks in it."""
    if said is not None:
        return said.shown if visible else said.unseen
    plain = " ".join(str(question or "").split())
    clean = clean_for_speech(speakable(plain))
    if clean == plain and len(plain.split()) <= 12:
        return plain
    risk = _may(word_kinds(plain))
    if visible:
        return f"I need your permission for something{risk}. Check the screen. Go ahead?"
    return f"{_sentence('I need your permission' + (' for something' + risk if risk else ''))} {clean}"
