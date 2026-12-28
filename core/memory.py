# ============================================================
# MEMORY MODULE
# ============================================================
#
# SQLite storage: conversation, facts, reminders, usage, routines and
# background job rows (Memory),
# per-task operational hints (TaskMemory) and resumable tasks (TaskStore).
#
# SECTION INDEX
#   1. FACT KEYWORDS AND NORMALIZATION
#   2. FACTS TYPED IN SETTINGS
#   3. BUILT-IN RECALL
#   4. ROUTINES
#   5. REMINDER TIMES
#   6. MEMORY DATABASE
#   7. TASK MEMORY
#   8. HINT SETTINGS
#   9. OPERATIONAL HINTS
#   10. TASK STORE
#   11. RESUMABLE STATUSES
#   12. TASK RECORD
#   13. TASK NAME SLUGS
#   14. RESUMABLE TASKS
# ============================================================

"""
core/memory.py — SQLite-backed conversation, fact, reminder, and usage memory.
"""

import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta
import difflib
import json

from .config import MISTAI_FACTS, USER_FACT_CATEGORIES


# ============================================================
# FACT KEYWORDS AND NORMALIZATION
# ============================================================

# SQL placeholder list for the user's own fact categories.
_USER_CATS = ",".join("?" * len(USER_FACT_CATEGORIES))


def _keywords(content):
    return " ".join(w.lower() for w in content.split() if len(w) > 3 and w.isalpha())


# Common question and filler words of 3+ letters that say nothing about a
# fact ("the", "what", "about"): left out of the fact word match so a
# question frame never matches every fact.
_MATCH_STOPWORDS = frozenset("""
    the and you your yours are was were has have had for with this that these those
    from about what which who whom whose how why when where can could would should
    will does did not but any all our his her him she they them their there here
    its mine myself yourself know tell please just also into than then very
    """.split())


# Words of a text for matching facts: punctuation stripped, case folded,
# 3+ letters, common question words dropped (recall_facts, both sides).
def _match_words(text):
    """The set of letter-only words of 3+ letters in ``text``, lower case,
    without _MATCH_STOPWORDS: "Color?" and a fact's last word "green." count
    as "color" and "green"."""
    words = re.findall(r"[^\W\d_]+", str(text or "").casefold())
    return {w for w in words if len(w) >= 3 and w not in _MATCH_STOPWORDS}


def _normalize_fact(text):
    return " ".join(str(text or "").casefold().split())


# ============================================================
# FACTS TYPED IN SETTINGS
# ============================================================
# Settings > ABOUT ME > "Add facts about me": the popup's text becomes one
# fact per non-empty line, a leading bullet or "1." / "1)" dropped, spaces
# collapsed, duplicates (any case) dropped. Caps: the whole text
# FACTS_TEXT_MAX_CHARS (over it nothing is saved), one fact FACT_MAX_CHARS
# (longer lines are left out), FACTS_PER_SAVE_MAX facts per save. Pure: no
# logging, no database (Api.add_my_facts stores them with import_facts).

# FACT SOURCES (facts.source): "user" = typed in the popup, imported, or
# remembered from a request with no outside text in it; "outside" = saved
# while the task had read outside text (a web page, another app...), after
# the user confirmed it. Outside facts never count as a source for the
# agent's Ownership block or its URL check; the Facts popup tags them.
FACT_SOURCES = ("user", "outside")

FACTS_TEXT_MAX_CHARS = 20_000
FACT_MAX_CHARS = 500
FACTS_PER_SAVE_MAX = 200
_FACT_BULLET_RX = re.compile(r"^\s*(?:[-*•·–]+|\d{1,3}[.)])\s+")


def parse_fact_lines(text):
    """(facts, info) for the popup's text; info = {too_big, duplicates,
    too_long, over}. Anything but a string counts as empty."""
    info = {"too_big": False, "duplicates": 0, "too_long": 0, "over": 0}
    text = text if isinstance(text, str) else ""
    if len(text) > FACTS_TEXT_MAX_CHARS:
        info["too_big"] = True
        return [], info
    facts, seen = [], set()
    for raw in text.splitlines():
        line = " ".join(_FACT_BULLET_RX.sub("", raw).split())
        key = _normalize_fact(line)
        if not key:
            continue
        if len(line) > FACT_MAX_CHARS:
            info["too_long"] += 1
        elif key in seen:
            info["duplicates"] += 1
        elif len(facts) >= FACTS_PER_SAVE_MAX:
            info["over"] += 1
        else:
            seen.add(key)
            facts.append(line)
    return facts, info


# ============================================================
# BUILT-IN RECALL
# ============================================================

def recall_builtin(query, limit=5):
    """MistAI's facts about itself (config.MISTAI_FACTS) that a question is
    about, best first; [] when none is. From code, never the database."""
    words = set(re.findall(r"[a-z]+", str(query or "").lower()))
    scored = []
    for text, tags in MISTAI_FACTS:
        score = len(words & set(tags)) + len(
            {w for w in words if len(w) > 3} & set(_keywords(text).split()))
        if score:
            scored.append((score, text))
    scored.sort(key=lambda x: -x[0])
    return [t for _, t in scored[:limit]]


# ============================================================
# ROUTINES
# ============================================================

# A routine is the user's own named, plain-language instructions (V2 plan 1b):
# a name, up to ROUTINE_TRIGGERS_MAX trigger phrases and up to
# ROUTINE_LINES_MAX lines of steps, stored in the ``routines`` table of
# memory.db (Memory ROUTINES (STORAGE) below; at most ROUTINES_MAX). The
# agent re-plans from the steps on every run under every safety gate; the
# Api checks the triggers (core/api.py INITIATIVE). Nothing is pre-approved.
ROUTINE_NAME_MAX = 40
ROUTINE_TRIGGERS_MAX = 5
ROUTINE_TRIGGER_MAX = 60
ROUTINE_TEXT_MAX = 1000
ROUTINE_LINES_MAX = 10
ROUTINES_MAX = 30

_ROUTINE_BULLET_RX = re.compile(r"^\s*(?:\d{1,2}\s*[.):]|[-*•]|step\s+\d{1,2}\s*[.):])\s*",
                                re.I)


def _routine_phrase(text):
    """One name or trigger: whitespace collapsed, quotes and end punctuation off."""
    text = " ".join(str(text or "").split())
    for _ in range(2):          # '"Focus mode".' -> quotes and end punctuation, in any order
        text = text.strip(" \"'“”‘’").rstrip(".!?,;:").strip()
    return text


# ------------------------------------------------------------
# ROUTINE COMMAND PARSING
# ------------------------------------------------------------

# The routine action's parameter as the model really writes it. Forgiving of
# harmless variations only: surrounding quotes/backticks, extra spaces, the
# action name or "save" repeated ("routine save save x|..."), a ':' or '='
# after the verb, segment labels ("name:", "triggers:", "steps:"), a trailing
# empty segment, ',' as well as ';' between triggers, a literal "\n" between
# steps, and a missing trigger segment (name|steps: the name is the trigger).
# Every safety rule (caps, clashes, instruction-like wording) still runs on
# the result in Api._routine_save; nothing here decides what is allowed.
_ROUTINE_VERB_RX = re.compile(
    r"^\s*(?:routine\b[\s:=\-]*)?(save|list|run)\b[\s:=\-]*((?:(?:save|routine)\b[\s:=\-]*)*)",
    re.I)
_ROUTINE_LABEL_RX = re.compile(r"^\s*(?:name|triggers?|phrases?|steps?|instructions?)\s*[:=]\s*",
                               re.I)
_ROUTINE_QUOTES = " \t\"'`“”‘’"


def parse_routine_command(text):
    """(verb, rest) for 'save' / 'list' / 'run', else (None, text). Leading
    quotes, a repeated action name or verb and a ':' are dropped."""
    text = str(text or "").strip().strip(_ROUTINE_QUOTES)
    m = _ROUTINE_VERB_RX.match(text)
    if not m:
        return None, text
    return m.group(1).lower(), text[m.end():].strip()


def split_routine_save(rest):
    """(name, triggers, steps, form) for a save's text after the verb, else
    None. form is "full" (name|triggers|steps) or "short" (name|steps, the
    name being the only trigger). Pipes inside the steps are kept."""
    parts = [p.strip() for p in str(rest or "").split("|")]
    while len(parts) > 2 and not parts[-1].strip(_ROUTINE_QUOTES + ".;,"):
        parts.pop()                                    # "name|triggers|steps|"
    parts = [_ROUTINE_LABEL_RX.sub("", p, count=1).strip(_ROUTINE_QUOTES) for p in parts]
    if len(parts) < 2 or not parts[0]:
        return None
    if len(parts) == 2:
        name, triggers, steps, form = parts[0], "", parts[1], "short"
    else:
        name, triggers, steps, form = parts[0], parts[1], "|".join(parts[2:]), "full"
    triggers = re.sub(r"[;,]", ";", triggers)
    if "\n" not in steps and "\\n" in steps:
        steps = steps.replace("\\n", "\n")
    return name, triggers, steps.strip(_ROUTINE_QUOTES), form


def clean_routine(name, triggers, instructions):
    """(record, None) or (None, error label). ``triggers`` is a list or a
    ";"-separated string; ``instructions`` one step per line (list bullets
    and numbers are dropped). Over a cap = refused, never cut: the user sees
    exactly what is saved. Labels: name, triggers, empty, too long, too many
    lines."""
    name = _routine_phrase(name)
    if not name or len(name) > ROUTINE_NAME_MAX or not re.search(r"[A-Za-z0-9]", name):
        return None, "name"
    if isinstance(triggers, str):
        triggers = triggers.split(";")
    seen, trig = {name.lower()}, []
    for t in triggers or []:
        t = _routine_phrase(t)
        if not t:
            continue
        if len(t) > ROUTINE_TRIGGER_MAX or not re.search(r"[A-Za-z0-9]", t):
            return None, "triggers"
        if t.lower() not in seen:
            seen.add(t.lower())
            trig.append(t)
    if len(trig) > ROUTINE_TRIGGERS_MAX:
        return None, "triggers"
    lines = []
    for raw in str(instructions or "").replace("\r", "\n").split("\n"):
        line = " ".join(_ROUTINE_BULLET_RX.sub("", raw, count=1).split())
        if line:
            lines.append(line)
    if not lines:
        return None, "empty"
    if len(lines) > ROUTINE_LINES_MAX:
        return None, "too many lines"
    if sum(len(x) for x in lines) + len(lines) - 1 > ROUTINE_TEXT_MAX:
        return None, "too long"
    return {"name": name, "triggers": trig, "lines": lines}, None


# ============================================================
# REMINDER TIMES
# ============================================================
# remind_me's "when" text -> a UTC epoch-seconds due time. Pure: "now" (epoch
# seconds) and the local UTC offset (offset_at(epoch) -> seconds) are
# injectable, so tests control the clock and DST. Understood: durations
# ("in 10 minutes", "2 hours", "1h30m", "half an hour", "an hour and a half",
# "in 2 days at 9"), clock times ("at 4", "4pm", "16:30", "noon", "midnight",
# "9 o'clock"), a day ("today", "tonight", "tomorrow", a weekday with an
# optional "next"/"this"/"on", "YYYY-MM-DD") and a part of the day
# ("morning" = am; "afternoon", "evening", "night", "tonight" = pm). A clock
# time with no am/pm is the next such time on that day ("at 4" = the next 4
# o'clock); with no day, today while it is still ahead, else tomorrow. A
# weekday that is today counts only while the time is ahead ("next" = a later
# day). Clock times are worked out in local wall-clock time and only then
# turned into UTC, so a DST change before the due time is honoured; durations
# are real elapsed seconds. Any word left over that is not a filler = not
# understood: the caller asks the user and stores nothing.

REMINDER_MAX_DAYS = 366
REMINDER_TEXT_CHARS = 60          # one reminder's text in notices and lists
REMINDER_MISSED_SHOWN = 5

# Problem labels (logged) -> the sentence for the model (never logged).
REMINDER_WHEN_PROBLEMS = {
    "unparsed": "I could not read that time.",
    "no-time": "That gives a day but no time of day.",
    "passed": "That time has already passed.",
    "too-far": f"That is more than {REMINDER_MAX_DAYS} days away.",
    "zero": "That duration is zero.",
}

_REM_UNIT_SECONDS = {
    "seconds": 1, "second": 1, "secs": 1, "sec": 1, "s": 1,
    "minutes": 60, "minute": 60, "mins": 60, "min": 60, "m": 60,
    "hours": 3600, "hour": 3600, "hrs": 3600, "hr": 3600, "h": 3600,
    "days": 86400, "day": 86400, "d": 86400,
    "weeks": 604800, "week": 604800, "wks": 604800, "wk": 604800, "w": 604800,
}
_REM_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "ninety": 90, "half": 0.5,
}
_REM_WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tues": 1, "tue": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thurs": 3, "thur": 3, "thu": 3, "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
_REM_FILLERS = {"at", "on", "in", "the", "this", "by", "around", "about", "of", "from",
                "now", "later", "and", "oclock", "after", "+"}
_REM_PM_PARTS = {"afternoon", "evening", "night", "tonight"}

_REM_UNITS_RX = "|".join(sorted(_REM_UNIT_SECONDS, key=len, reverse=True))
_REM_NUMS_RX = "|".join(sorted(_REM_NUMBER_WORDS, key=len, reverse=True))
# A digit number may touch its unit ("1h30m"); a number word needs a space
# ("an hour"), so "9 am" is never "a m(inute)".
_REM_DURATION_RX = re.compile(
    r"(?:(?<![\d.:])(\d+(?:\.\d+)?)\s*|(?<![a-z])(" + _REM_NUMS_RX + r")\s+)("
    + _REM_UNITS_RX + r")(?![a-z])(\s+and\s+a\s+half\b)?")
_REM_DATE_RX = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_REM_CLOCK_RX = re.compile(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?:\s*oclock)?(?![\d:])")
_REM_EPOCH = datetime(1970, 1, 1)


# ------------------------------------------------------------
# Local offset: the OS's UTC offset (DST included) at an epoch time
# ------------------------------------------------------------
def reminder_local_offset(epoch):
    import time as _time

    return _time.localtime(epoch).tm_gmtoff


# ------------------------------------------------------------
# Epoch seconds -> naive local wall-clock datetime
# ------------------------------------------------------------
def _rem_wall_of(epoch, offset_at):
    return _REM_EPOCH + timedelta(seconds=epoch + offset_at(epoch))


# ------------------------------------------------------------
# Naive local wall-clock datetime -> epoch seconds (DST-aware)
# ------------------------------------------------------------
def _rem_epoch_of(wall, offset_at):
    """A repeated (fall-back) hour takes its first occurrence; a skipped
    (spring-forward) time moves forward by the gap, as clocks do."""
    w = (wall - _REM_EPOCH).total_seconds()
    offsets = {offset_at(w - 43200), offset_at(w), offset_at(w + 43200)}
    fits = [w - o for o in offsets if offset_at(w - o) == o]
    return min(fits) if fits else w - offset_at(w - 43200)


# ------------------------------------------------------------
# Normalize the "when" text into plain lowercase words
# ------------------------------------------------------------
def _rem_normalize(text):
    t = " " + str(text or "").lower() + " "
    t = re.sub(r"\ba\.\s*m\.?", "am", t)
    t = re.sub(r"\bp\.\s*m\.?", "pm", t)
    t = re.sub(r"o['’]?\s*clock", " oclock", t)
    t = re.sub(r"(\d)\.(\d\d)(?!\d)", r"\1:\2", t)          # 4.30 -> 4:30
    t = re.sub(r"\bhalf\s+an?\s+", "half ", t)                # half an hour -> half hour
    t = re.sub(r"[,;!?()\"']|\.(?!\d)", " ", t)
    return " ".join(t.split())


# ------------------------------------------------------------
# Parse remind_me's "when" text into a UTC epoch due time
# ------------------------------------------------------------
def parse_reminder_when(text, now=None, offset_at=None):
    """(due_epoch, None), (None, None) for an empty "when" (a plain note), or
    (None, problem label from REMINDER_WHEN_PROBLEMS)."""
    import time as _time

    now = float(_time.time() if now is None else now)
    offset_at = offset_at or reminder_local_offset
    t = _rem_normalize(text)
    if not t or t in ("none", "no time", "-"):
        return None, None
    # Durations first (their numbers are not clock times).
    seconds, day_only = 0.0, True
    for m in list(_REM_DURATION_RX.finditer(t)):
        n = float(m.group(1)) if m.group(1) else _REM_NUMBER_WORDS[m.group(2)]
        unit = _REM_UNIT_SECONDS[m.group(3)]
        if m.group(4):
            n += 0.5
        seconds += n * unit
        day_only = day_only and unit >= 86400 and float(n).is_integer()
    had_duration = bool(_REM_DURATION_RX.search(t))
    t = _REM_DURATION_RX.sub(" ", t)
    date = None
    m = _REM_DATE_RX.search(t)
    if m:
        try:
            date = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        except ValueError:
            return None, "unparsed"
        t = _REM_DATE_RX.sub(" ", t, count=1)
    clocks = []                 # [(hour, minute, ampm or "")]
    for word, hour in (("noon", 12), ("midday", 12), ("midnight", 0)):
        if re.search(r"\b" + word + r"\b", t):
            clocks.append((hour, 0, "fixed"))
            t = re.sub(r"\b" + word + r"\b", " ", t)
    if re.search(r"\bin\s+\d", t):
        return None, "unparsed"        # "in 10" with no unit is not a clock time
    for m in _REM_CLOCK_RX.finditer(t):
        clock = (int(m.group(1)), int(m.group(2) or 0), m.group(3) or "")
        if not (clock[:2] == (12, 0) and any(c[2] == "fixed" for c in clocks)):
            clocks.append(clock)       # "12 noon" is one time
    t = _REM_CLOCK_RX.sub(" ", t)
    words = t.split()
    day_word, weekday, nxt, part = None, None, False, None
    rest = []
    for w in words:
        if w in ("today", "tonight", "tomorrow", "tmrw", "tmr"):
            if day_word or weekday is not None:
                return None, "unparsed"
            day_word = "today" if w in ("today", "tonight") else "tomorrow"
            if w == "tonight":
                part = "pm"
        elif w in _REM_WEEKDAYS:
            if day_word or weekday is not None:
                return None, "unparsed"
            weekday = _REM_WEEKDAYS[w]
        elif w == "next":
            nxt = True
        elif w == "morning":
            part = "am"
        elif w in _REM_PM_PARTS:
            part = "pm"
        elif w not in _REM_FILLERS:
            rest.append(w)
    if rest or len(clocks) > 1 or (nxt and weekday is None):
        return None, "unparsed"
    has_day = date is not None or day_word is not None or weekday is not None
    if had_duration and not clocks and not has_day and part is None:
        if seconds <= 0:
            return None, "zero"
        if seconds > REMINDER_MAX_DAYS * 86400:
            return None, "too-far"
        return now + seconds, None
    if had_duration and not (day_only and clocks and not has_day):
        return None, "unparsed"        # a duration mixed with a day or a part only
    if not clocks:
        return None, ("no-time" if (has_day or part) else "unparsed")
    hour, minute, ampm = clocks[0]
    if minute > 59:
        return None, "unparsed"
    if ampm == "fixed":
        hours = [hour]
    elif ampm:
        if not 1 <= hour <= 12:
            return None, "unparsed"
        hours = [hour % 12 + (12 if ampm == "pm" else 0)]
    elif hour > 23:
        return None, "unparsed"
    elif hour == 0 or hour > 12:
        hours = [hour]
    elif part == "am":
        hours = [hour % 12]
    elif part == "pm":
        hours = [hour % 12 + 12]
    else:
        hours = sorted({hour % 12, hour % 12 + 12})   # "at 4": the next 4 o'clock
    today = _rem_wall_of(now, offset_at).date()
    if had_duration:
        days = [today + timedelta(days=int(round(seconds / 86400)))]
    elif date is not None:
        days = [date]
    elif day_word == "tomorrow":
        days = [today + timedelta(days=1)]
    elif day_word == "today":
        days = [today]
    elif weekday is not None:
        ahead = (weekday - today.weekday()) % 7
        if nxt and ahead == 0:
            ahead = 7
        days = [today + timedelta(days=ahead)]
        if ahead == 0:
            days.append(today + timedelta(days=7))
    else:
        days = [today, today + timedelta(days=1)]
    for day in days:
        for h in hours:
            wall = datetime(day.year, day.month, day.day) + timedelta(hours=h, minutes=minute)
            due = _rem_epoch_of(wall, offset_at)
            if due > now:
                if due - now > REMINDER_MAX_DAYS * 86400:
                    return None, "too-far"
                return due, None
    return None, "passed"


# ------------------------------------------------------------
# A due time for people: "today at 4:00 PM", "Friday at 9:30 AM"
# ------------------------------------------------------------
def format_reminder_due(epoch, now=None, offset_at=None):
    import time as _time

    if epoch is None:
        return ""
    offset_at = offset_at or reminder_local_offset
    now = float(_time.time() if now is None else now)
    wall = _rem_wall_of(float(epoch), offset_at)
    today = _rem_wall_of(now, offset_at).date()
    h12 = wall.hour % 12 or 12
    clock = str(h12) + ":" + format(wall.minute, "02d") + (" PM" if wall.hour >= 12 else " AM")
    days = (wall.date() - today).days
    if days == 0:
        day = "today"
    elif days == 1:
        day = "tomorrow"
    elif days == -1:
        day = "yesterday"
    elif 1 < days < 7:
        day = wall.strftime("%A")
    else:
        day = wall.strftime("%a ") + str(wall.day) + wall.strftime(" %b")
        if wall.year != today.year:
            day += " " + str(wall.year)
    return day + " at " + clock


# ------------------------------------------------------------
# One reminder's text, cut for notices and lists
# ------------------------------------------------------------
def reminder_text_cut(text, n=REMINDER_TEXT_CHARS):
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 3].rstrip() + "..."


# ------------------------------------------------------------
# The notice for reminders that are due now
# ------------------------------------------------------------
def reminders_due_text(texts):
    """"Reminder: X" for one, "Reminders: X; Y" for several."""
    texts = [reminder_text_cut(t) for t in texts if str(t or "").strip()] or ["(no text)"]
    return ("Reminder: " if len(texts) == 1 else "Reminders: ") + "; ".join(texts)


# ------------------------------------------------------------
# The one notice for reminders that came due while Mist was closed
# ------------------------------------------------------------
def missed_reminders_line(rows, now=None, offset_at=None):
    """``rows``: [(text, due_epoch)]. "" when there are none."""
    rows = [r for r in (rows or []) if r]
    if not rows:
        return ""
    shown = "; ".join(reminder_text_cut(text) + " (" + format_reminder_due(due, now, offset_at) + ")"
                      for text, due in rows[:REMINDER_MISSED_SHOWN])
    more = len(rows) - REMINDER_MISSED_SHOWN
    head = ("You missed a reminder" if len(rows) == 1
            else "You missed " + str(len(rows)) + " reminders")
    return (head + " while Mist was closed: " + shown
            + ("; and " + str(more) + " more." if more > 0 else "."))


# ============================================================
# MEMORY DATABASE
# ============================================================

class Memory:
    def __init__(self):
        from .config import memory_db_path

        db = memory_db_path()
        os.makedirs(os.path.dirname(db) or ".", exist_ok=True)
        self.conn = sqlite3.connect(db, check_same_thread=False)
        self._lock = threading.Lock()
        self._init()

    def _init(self):
        with self._lock:
            self.conn.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT, message TEXT, timestamp TEXT, summary TEXT);
                CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, parameter TEXT, success INTEGER DEFAULT 1, timestamp TEXT);
                CREATE TABLE IF NOT EXISTS user_profile (key TEXT PRIMARY KEY, value TEXT, updated TEXT);
                CREATE TABLE IF NOT EXISTS facts (id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT, content TEXT, importance INTEGER DEFAULT 1, keywords TEXT, timestamp TEXT);
                CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT, due_time TEXT, done INTEGER DEFAULT 0, created TEXT);
                CREATE TABLE IF NOT EXISTS app_usage (app TEXT PRIMARY KEY, open_count INTEGER DEFAULT 1, last_used TEXT);
                CREATE TABLE IF NOT EXISTS session_summaries (id INTEGER PRIMARY KEY AUTOINCREMENT, summary TEXT, message_range TEXT, created TEXT);
            """)
            self.conn.commit()
        for sql in [
            "ALTER TABLE facts ADD COLUMN keywords TEXT",
            "ALTER TABLE conversations ADD COLUMN summary TEXT",
            # Reminders that fire (REMINDER TIMES): UTC epoch seconds; NULL =
            # an undated note / a row from before (left untouched).
            "ALTER TABLE reminders ADD COLUMN due_at INTEGER",
            "ALTER TABLE reminders ADD COLUMN fired_at INTEGER",
            # FACT SOURCES: where a fact came from. Every row from before
            # counts as the user's own ("user"); "outside" = saved while the
            # task had read outside text, after the user confirmed it.
            "ALTER TABLE facts ADD COLUMN source TEXT DEFAULT 'user'",
            # Outside text in an answer (config write_untrusted): 0 none, 1
            # built on such an answer, 2 the task itself read outside text.
            "ALTER TABLE conversations ADD COLUMN outside INTEGER DEFAULT 0",
        ]:
            try:
                self.conn.execute(sql)
                self.conn.commit()
            except Exception:
                pass
        self.prune_conversations()

    def prune_conversations(self):
        """Delete conversation turns older than config.history_hours(); newer
        rows are untouched. Runs at startup and on every insert."""
        from .config import history_hours

        try:
            cutoff = (datetime.now() - timedelta(hours=history_hours())).isoformat()
        except OverflowError:
            return                                  # "keep forever"
        with self._lock:
            # isoformat() strings sort in time order (see get_recent_conversations)
            self.conn.execute("DELETE FROM conversations WHERE timestamp < ?", (cutoff,))
            self.conn.commit()

    def add_conversation(self, role, message, outside=0):
        with self._lock:
            self.conn.execute(
                "INSERT INTO conversations (role,message,timestamp,outside) VALUES (?,?,?,?)",
                (role, message, datetime.now().isoformat(), int(outside or 0)),
            )
            self.conn.commit()
        self.prune_conversations()

    def recent_outside_level(self, limit=12, since=None):
        """The highest outside level (0-2) among the last ``limit`` turns."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT outside FROM conversations WHERE timestamp >= ? "
                "ORDER BY id DESC LIMIT ?", (since or "", limit)).fetchall()
        return max((int(r[0] or 0) for r in rows), default=0)

    def get_recent_conversations(self, limit=12, since=None):
        # since: ISO timestamp; rows are stored via isoformat(), so string order is time order.
        with self._lock:
            rows = self.conn.execute(
                "SELECT role,message FROM conversations WHERE timestamp >= ? "
                "ORDER BY id DESC LIMIT ?",
                (since or "", limit),
            ).fetchall()
            summaries = self.conn.execute(
                "SELECT summary FROM session_summaries ORDER BY id DESC LIMIT 3"
            ).fetchall()
        result = []
        if summaries:
            for s in reversed(summaries):
                result.append(("summary", s[0]))
        result.extend(reversed(rows))
        return result

    def add_action(self, action, success=True):
        """One row per executed action: its name, success and time. The
        parameter column stays empty -- a parameter can be typed text, a
        message, a contact or a command (ToolRegistry.observed needs none)."""
        with self._lock:
            self.conn.execute(
                "INSERT INTO actions (action,parameter,success,timestamp) VALUES (?,'',?,?)",
                (action, 1 if success else 0, datetime.now().isoformat()),
            )
            self.conn.commit()

    def get_recent_actions(self, limit=5):
        with self._lock:
            rows = self.conn.execute(
                "SELECT action,parameter FROM actions ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [f"{r[0]}({r[1]})" for r in rows]

    def set_profile(self, key, value):
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO user_profile (key,value,updated) VALUES (?,?,?)",
                (key, value, datetime.now().isoformat()),
            )
            self.conn.commit()

    def get_profile(self, key, default=None):
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM user_profile WHERE key=?", (key,)
            ).fetchone()
        return row[0] if row else default

    def delete_profile(self, key):
        """Delete the one user_profile row ``key`` (exact); True if it existed."""
        with self._lock:
            cur = self.conn.execute("DELETE FROM user_profile WHERE key=?", (key,))
            self.conn.commit()
        return cur.rowcount > 0

    def count_profile_prefix(self, prefix):
        """How many user_profile keys start with prefix (exact, no LIKE)."""
        with self._lock:
            row = self.conn.execute(
                "SELECT COUNT(*) FROM user_profile WHERE substr(key,1,?)=?",
                (len(prefix), prefix),
            ).fetchone()
        return int(row[0]) if row else 0

    def delete_profile_prefix(self, prefix):
        """Delete only the user_profile rows whose key starts with prefix."""
        with self._lock:
            cur = self.conn.execute(
                "DELETE FROM user_profile WHERE substr(key,1,?)=?", (len(prefix), prefix)
            )
            self.conn.commit()
        return cur.rowcount

    def remember_fact(self, content, category="general", importance=1, source="user"):
        """Store one fact. source: "user" (the user's own words) or "outside"
        (saved while the task had read outside text; FACT SOURCES)."""
        kw = _keywords(content)
        source = source if source in FACT_SOURCES else "user"
        with self._lock:
            self.conn.execute(
                "INSERT INTO facts (category,content,importance,keywords,timestamp,source) "
                "VALUES (?,?,?,?,?,?)",
                (category, content, importance, kw, datetime.now().isoformat(), source),
            )
            self.conn.commit()

    def recall_facts(self, category=None, limit=5, query=None, user_only=False):
        """The user's own facts only (USER_FACT_CATEGORIES): rows an older
        version seeded are kept but never returned. user_only: leave out the
        facts saved from outside text (FACT SOURCES), as the Ownership block
        and the URL check need."""
        only = " AND COALESCE(source,'user')='user'" if user_only else ""
        with self._lock:
            if query:
                rows = self.conn.execute(
                    "SELECT content,keywords,importance FROM facts "
                    f"WHERE category IN ({_USER_CATS}){only} "
                    "ORDER BY importance DESC,id DESC LIMIT 50",
                    USER_FACT_CATEGORIES,
                ).fetchall()
                qw = _match_words(query)
                # Only facts that share a word with the question: an unrelated
                # fact is not an answer (and would hide MistAI's own facts).
                # Words come from the fact's text read the same way as the
                # question (punctuation dropped), not the stored keywords, so
                # a fact's last word ("... is green.") matches too.
                scored = sorted(
                    [
                        (hits * 10 + imp, c)
                        for c, kw, imp in rows
                        if (hits := len(qw & _match_words(c)))
                    ],
                    key=lambda x: -x[0],
                )
                return [c for _, c in scored[:limit]]
            elif category:
                if category not in USER_FACT_CATEGORIES:
                    return []
                rows = self.conn.execute(
                    f"SELECT content FROM facts WHERE category=?{only} "
                    "ORDER BY importance DESC,id DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    f"SELECT content FROM facts WHERE category IN ({_USER_CATS}){only} "
                    "ORDER BY importance DESC,id DESC LIMIT ?",
                    (*USER_FACT_CATEGORIES, limit),
                ).fetchall()
        return [r[0] for r in rows]

    # ------------------------------------------------------------
    # The user's facts as a list (Settings / the sidebar's Facts popup)
    # ------------------------------------------------------------
    def list_user_facts(self):
        """The user's own facts (USER_FACT_CATEGORIES), newest first:
        [(id, content, category, timestamp)]. The sidebar count and the
        popup both come from this one list. Seeded rows are never listed."""
        with self._lock:
            return self.conn.execute(
                "SELECT id,content,category,timestamp FROM facts "
                f"WHERE category IN ({_USER_CATS}) ORDER BY id DESC",
                USER_FACT_CATEGORIES,
            ).fetchall()

    # Title: the ids of the user's facts that were saved from outside text
    def outside_fact_ids(self):
        """{id} of the user's facts whose source is "outside" (FACT SOURCES)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id FROM facts WHERE source='outside' "
                f"AND category IN ({_USER_CATS})", USER_FACT_CATEGORIES).fetchall()
        return {int(r[0]) for r in rows}

    # ------------------------------------------------------------
    # Edit one of the user's facts (the save path's rules: one line)
    # ------------------------------------------------------------
    def update_fact(self, fact_id, text):
        """Replace one user fact's text. The new text goes through
        parse_fact_lines, like a save: it must be exactly one fact of at most
        FACT_MAX_CHARS, and not the same as another of the user's facts (any
        case). Keywords are recomputed. Only rows in USER_FACT_CATEGORIES
        change. Returns (ok, label): label in "edited", "unchanged", "empty",
        "too-long", "one-line", "duplicate", "not-found"."""
        raw = text if isinstance(text, str) else ""
        if len(raw) > FACTS_TEXT_MAX_CHARS:
            return False, "too-long"
        facts, info = parse_fact_lines(raw)
        if info["too_long"]:
            return False, "too-long"
        if not facts:
            return False, "empty"
        if len(facts) > 1 or info["duplicates"]:
            return False, "one-line"
        line = facts[0]
        key = _normalize_fact(line)
        with self._lock, self.conn:
            row = self.conn.execute(
                f"SELECT content FROM facts WHERE id=? AND category IN ({_USER_CATS})",
                (int(fact_id), *USER_FACT_CATEGORIES)).fetchone()
            if row is None:
                return False, "not-found"
            if row[0] == line:
                return True, "unchanged"
            others = self.conn.execute(
                f"SELECT content FROM facts WHERE id<>? AND category IN ({_USER_CATS})",
                (int(fact_id), *USER_FACT_CATEGORIES)).fetchall()
            if any(_normalize_fact(c) == key for (c,) in others):
                return False, "duplicate"
            # Edited in the popup = the user's own words now (FACT SOURCES).
            self.conn.execute(
                "UPDATE facts SET content=?, keywords=?, source='user' WHERE id=? AND category IN "
                f"({_USER_CATS})", (line, _keywords(line), int(fact_id), *USER_FACT_CATEGORIES))
        return True, "edited"

    # ------------------------------------------------------------
    # Delete one of the user's facts (never a seeded or other row)
    # ------------------------------------------------------------
    def delete_fact(self, fact_id):
        """Remove one fact in USER_FACT_CATEGORIES. True when a row went."""
        with self._lock, self.conn:
            cur = self.conn.execute(
                f"DELETE FROM facts WHERE id=? AND category IN ({_USER_CATS})",
                (int(fact_id), *USER_FACT_CATEGORIES))
        return cur.rowcount == 1

    def log_app_usage(self, app):
        with self._lock:
            self.conn.execute(
                "INSERT INTO app_usage (app,open_count,last_used) VALUES (?,1,?) "
                "ON CONFLICT(app) DO UPDATE SET open_count=open_count+1,last_used=excluded.last_used",
                (app.lower(), datetime.now().isoformat()),
            )
            self.conn.commit()

    def get_frequent_apps(self, limit=5):
        with self._lock:
            rows = self.conn.execute(
                "SELECT app FROM app_usage ORDER BY open_count DESC LIMIT ?", (limit,)
            ).fetchall()
        return [r[0] for r in rows]

    def add_reminder(self, content, due_time=None, due_at=None):
        """Store a reminder; ``due_at`` (UTC epoch seconds) makes it fire,
        ``due_time`` is the raw text kept for display. Returns the new id."""
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO reminders (content,due_time,created,due_at) VALUES (?,?,?,?)",
                (content, due_time, datetime.now().isoformat(),
                 None if due_at is None else int(due_at)),
            )
            self.conn.commit()
            return cur.lastrowid

    def get_pending_reminders(self):
        """Not done and not fired: dated ones soonest first, then undated
        notes (oldest first). (id, content, due_time, due_at)."""
        with self._lock:
            return self.conn.execute(
                "SELECT id,content,due_time,due_at FROM reminders WHERE done=0 AND fired_at IS NULL"
                " ORDER BY due_at IS NULL, due_at, id"
            ).fetchall()

    def due_reminders(self, now):
        """Dated reminders due at ``now`` (epoch) and not fired, soonest
        first. (id, content, due_at)."""
        with self._lock:
            return self.conn.execute(
                "SELECT id,content,due_at FROM reminders WHERE done=0 AND fired_at IS NULL"
                " AND due_at IS NOT NULL AND due_at <= ? ORDER BY due_at, id",
                (int(now),),
            ).fetchall()

    def next_reminder_due(self):
        """The soonest unfired due time (epoch), or None."""
        with self._lock:
            row = self.conn.execute(
                "SELECT MIN(due_at) FROM reminders WHERE done=0 AND fired_at IS NULL"
                " AND due_at IS NOT NULL"
            ).fetchone()
        return row[0] if row else None

    def complete_reminder(self, rid, fired_at=None):
        """Mark a reminder done. With ``fired_at`` it is the firing claim:
        only the caller whose UPDATE changed the row (fired_at was still NULL)
        gets True, so two checkers or two instances never fire one twice. The
        row must also still be due at ``fired_at``: a reminder the user moved
        later (update_reminder) after the checker read it is not fired."""
        with self._lock:
            if fired_at is None:
                cur = self.conn.execute("UPDATE reminders SET done=1 WHERE id=?", (rid,))
            else:
                cur = self.conn.execute(
                    "UPDATE reminders SET done=1, fired_at=? WHERE id=? AND fired_at IS NULL"
                    " AND (due_at IS NULL OR due_at <= ?)",
                    (int(fired_at), rid, int(fired_at)))
            self.conn.commit()
            return cur.rowcount == 1

    # ------------------------------------------------------------
    # Edit a pending reminder's text and/or time (Settings popup)
    # ------------------------------------------------------------
    def update_reminder(self, rid, content=None, due_time=None, due_at=None, set_due=False):
        """Change one reminder that has not fired and is not done: ``content``
        when given; with ``set_due`` the time (``due_at`` epoch, ``due_time``
        the raw text). One UPDATE guarded by ``fired_at IS NULL``, so it and
        the checker's claim (complete_reminder) never both win. Returns
        "edited", "fired" (it already went off or was completed) or
        "not-found"."""
        sets, args = [], []
        if content is not None:
            sets.append("content=?")
            args.append(content)
        if set_due:
            sets += ["due_at=?", "due_time=?"]
            args += [None if due_at is None else int(due_at), due_time]
        with self._lock:
            if sets:
                cur = self.conn.execute(
                    f"UPDATE reminders SET {', '.join(sets)} WHERE id=? AND done=0"
                    " AND fired_at IS NULL", (*args, int(rid)))
                self.conn.commit()
                if cur.rowcount == 1:
                    return "edited"
            row = self.conn.execute(
                "SELECT done, fired_at FROM reminders WHERE id=?", (int(rid),)).fetchone()
        if row is None:
            return "not-found"
        return "fired" if (row[0] or row[1] is not None) else "edited"

    def delete_reminder(self, rid):
        """Settings' cancel: remove one reminder. True when a row went."""
        with self._lock:
            cur = self.conn.execute("DELETE FROM reminders WHERE id=?", (int(rid),))
            self.conn.commit()
            return cur.rowcount == 1

    def get_stats(self):
        with self._lock:
            return {
                "conversations": self.conn.execute(
                    "SELECT COUNT(*) FROM conversations"
                ).fetchone()[0],
                "actions": self.conn.execute("SELECT COUNT(*) FROM actions").fetchone()[
                    0
                ],
                "facts": self.conn.execute(
                    f"SELECT COUNT(*) FROM facts WHERE category IN ({_USER_CATS})",
                    USER_FACT_CATEGORIES,
                ).fetchone()[0],
                "pending_reminders": self.conn.execute(
                    "SELECT COUNT(*) FROM reminders WHERE done=0 AND fired_at IS NULL"
                ).fetchone()[0],
            }

    def import_facts(self, contents):
        """Add the user's own facts (category "imported") in one transaction.

        - already one of the user's facts (any spelling/case), or twice in the
          list: skipped;
        - EXACTLY the text of a row an older version seeded ("system",
          "personal", "work"): that row is restored -- its category becomes
          "imported", nothing else changes. One row per fact (the oldest), so
          duplicate seeded copies stay ignored;
        - otherwise: inserted.

        Nothing is ever deleted. Returns (added, skipped, restored)."""
        now = datetime.now().isoformat()
        seeded_cats = ("system", "personal", "work")
        with self._lock, self.conn:
            rows = self.conn.execute(
                "SELECT id, category, content FROM facts ORDER BY id").fetchall()
            mine = {_normalize_fact(c) for _i, cat, c in rows if cat in USER_FACT_CATEGORIES}
            anywhere = {_normalize_fact(c) for _i, _cat, c in rows}
            seeded = {}
            for rid, cat, content in rows:
                if cat in seeded_cats:
                    seeded.setdefault(content, rid)            # the oldest copy
            new, restore, skipped = [], [], 0
            for text in contents:
                line, key = str(text).strip(), _normalize_fact(text)
                if not key or key in mine:
                    skipped += 1
                elif line in seeded:
                    restore.append(seeded[line])
                    mine.add(key)
                elif key in anywhere:
                    skipped += 1        # a seeded row, but not the exact text
                else:
                    new.append(" ".join(line.split()))
                    mine.add(key)
                    anywhere.add(key)
            self.conn.executemany(
                "UPDATE facts SET category='imported' WHERE id=?", [(i,) for i in restore])
            self.conn.executemany(
                "INSERT INTO facts (category,content,importance,keywords,timestamp) "
                "VALUES ('imported',?,1,?,?)",
                [(t, _keywords(t), now) for t in new],
            )
        return len(new), skipped, len(restore)

    # ------------------------------------------------------------
    # ROUTINES (STORAGE)
    # ------------------------------------------------------------

    def _routines_table(self):
        with self._lock:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS routines (name TEXT PRIMARY KEY COLLATE NOCASE, "
                "triggers TEXT, instructions TEXT, created TEXT, last_run TEXT, "
                "run_count INTEGER DEFAULT 0)")
            self.conn.commit()

    def list_routines(self):
        """Every saved routine: [{name, triggers, lines, created, last_run,
        run_count}], oldest first."""
        self._routines_table()
        with self._lock:
            rows = self.conn.execute(
                "SELECT name,triggers,instructions,created,last_run,run_count FROM routines "
                "ORDER BY created, name").fetchall()
        out = []
        for name, triggers, text, created, last_run, count in rows:
            try:
                trig = [str(t) for t in json.loads(triggers or "[]")]
            except Exception:
                trig = []
            out.append({"name": name, "triggers": trig,
                        "lines": [ln for ln in str(text or "").split("\n") if ln.strip()],
                        "created": created or "", "last_run": last_run or "",
                        "run_count": int(count or 0)})
        return out

    def save_routine(self, record):
        """Store a ``clean_routine`` record: ("saved"|"updated", None), or
        (None, "limit") when ROUTINES_MAX routines are already saved."""
        self._routines_table()
        now = datetime.now().isoformat()
        with self._lock:
            exists = self.conn.execute(
                "SELECT created,last_run,run_count FROM routines WHERE name=?",
                (record["name"],)).fetchone()
            if not exists:
                count = self.conn.execute("SELECT COUNT(*) FROM routines").fetchone()[0]
                if count >= ROUTINES_MAX:
                    return None, "limit"
            self.conn.execute("DELETE FROM routines WHERE name=?", (record["name"],))
            self.conn.execute(
                "INSERT INTO routines (name,triggers,instructions,created,last_run,run_count) "
                "VALUES (?,?,?,?,?,?)",
                (record["name"], json.dumps(record["triggers"]), "\n".join(record["lines"]),
                 exists[0] if exists else now, exists[1] if exists else None,
                 exists[2] if exists else 0))
            self.conn.commit()
        return ("updated" if exists else "saved"), None

    def delete_routine(self, name):
        """Delete one routine by name (case-insensitive); True if it existed."""
        self._routines_table()
        with self._lock:
            cur = self.conn.execute("DELETE FROM routines WHERE name=?", (str(name or ""),))
            self.conn.commit()
        return cur.rowcount > 0

    def delete_all_routines(self):
        """Delete every routine; the number deleted."""
        self._routines_table()
        with self._lock:
            cur = self.conn.execute("DELETE FROM routines")
            self.conn.commit()
        return cur.rowcount

    def mark_routine_run(self, name):
        """Count one run of the routine and stamp its last run."""
        self._routines_table()
        with self._lock:
            self.conn.execute(
                "UPDATE routines SET run_count=run_count+1, last_run=? WHERE name=?",
                (datetime.now().isoformat(), str(name or "")))
            self.conn.commit()

    # ------------------------------------------------------------
    # BACKGROUND JOBS (STORAGE)
    # ------------------------------------------------------------
    # One small row per background job (live_state JOB RUNNER): id, kind, a
    # short title, state and times (epoch seconds). Created on first use
    # (CREATE TABLE IF NOT EXISTS: an older database gains it safely); only
    # the newest JOB_ROWS_KEEP rows are kept.
    JOB_ROWS_KEEP = 20

    # Create the jobs table when it is missing (safe on any older database)
    def _jobs_table(self):
        with self._lock:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, kind TEXT, title TEXT, "
                "state TEXT, created_at REAL, started_at REAL, ended_at REAL)")
            self.conn.commit()

    # Insert a new job row (state "queued") and prune the oldest rows
    def job_add(self, job_id, kind, title, state="queued", created_at=None):
        self._jobs_table()
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO jobs (id,kind,title,state,created_at) VALUES (?,?,?,?,?)",
                (str(job_id), str(kind or "")[:40], str(title or "")[:80], str(state),
                 float(created_at if created_at is not None else datetime.now().timestamp())))
            self.conn.execute(
                "DELETE FROM jobs WHERE id NOT IN (SELECT id FROM jobs ORDER BY created_at DESC "
                "LIMIT ?)", (self.JOB_ROWS_KEEP,))
            self.conn.commit()

    # Change a job row's state (and its start/end time when given)
    def job_set_state(self, job_id, state, started_at=None, ended_at=None):
        self._jobs_table()
        with self._lock:
            cur = self.conn.execute(
                "UPDATE jobs SET state=?, started_at=COALESCE(?, started_at), "
                "ended_at=COALESCE(?, ended_at) WHERE id=?",
                (str(state), started_at, ended_at, str(job_id)))
            self.conn.commit()
            return cur.rowcount == 1

    # At launch: every job still running (or queued) becomes interrupted
    def jobs_mark_interrupted(self, now=None):
        """Rows left "running" or "queued" by a run that ended mid-job
        (MistAI closed or crashed) become "interrupted". Returns them as
        [(id, title)], oldest first; a second call finds none."""
        self._jobs_table()
        now = datetime.now().timestamp() if now is None else now
        with self._lock, self.conn:
            rows = self.conn.execute(
                "SELECT id, title FROM jobs WHERE state IN ('running','queued') "
                "ORDER BY created_at").fetchall()
            self.conn.executemany(
                "UPDATE jobs SET state='interrupted', ended_at=? WHERE id=? "
                "AND state IN ('running','queued')", [(now, r[0]) for r in rows])
        return [(r[0], r[1] or "") for r in rows]

    # The newest job rows, as dicts
    def list_jobs(self, limit=10):
        self._jobs_table()
        with self._lock:
            rows = self.conn.execute(
                "SELECT id,kind,title,state,created_at,started_at,ended_at FROM jobs "
                "ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
        keys = ("id", "kind", "title", "state", "created_at", "started_at", "ended_at")
        return [dict(zip(keys, r)) for r in rows]

    # ------------------------------------------------------------
    # PEOPLE THE USER MESSAGED
    # ------------------------------------------------------------
    # Names only (no app, message or time), as spelling hints for the on-PC
    # speech engine (core/stt.py, the only reader). Kept out of user_profile,
    # which never holds a contact's name.

    # Create the table when it is missing (safe on any older database)
    def _people_table(self):
        self.conn.execute("CREATE TABLE IF NOT EXISTS messaged_people "
                          "(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)")

    # Put one name first; only the newest ``keep`` names stay
    def add_messaged_person(self, name, keep):
        with self._lock, self.conn:
            self._people_table()
            rows = self.conn.execute("SELECT id, name FROM messaged_people").fetchall()
            self.conn.executemany("DELETE FROM messaged_people WHERE id=?",
                                  [(i,) for i, n in rows if n.casefold() == name.casefold()])
            self.conn.execute("INSERT INTO messaged_people (name) VALUES (?)", (name,))
            self.conn.execute("DELETE FROM messaged_people WHERE id NOT IN "
                              "(SELECT id FROM messaged_people ORDER BY id DESC LIMIT ?)", (keep,))

    # The names, newest first
    def messaged_people(self):
        with self._lock, self.conn:
            self._people_table()
            return [r[0] for r in self.conn.execute(
                "SELECT name FROM messaged_people ORDER BY id DESC")]


# ============================================================
# TASK MEMORY
# ============================================================

# core/task_memory.py — operational memory: what actions worked or failed
# before, at a pattern level (not tied to specific literal parameters like a
# recipient's name). Separate from core/memory.py's conversational/fact
# memory on purpose -- this is "MistAI's learned experience," not "things
# the user told MistAI about themselves."
#
# Goal A: don't repeat known failures (e.g. re-investigating a nonexistent
# app every single time it's asked to open).
# Goal B: reuse known-good strategies (e.g. prefer quick_message for
# Discord messaging once it's proven to work, instead of re-deriving via
# UIA/OCR every time).

# ============================================================
# HINT SETTINGS
# ============================================================

# A signature key shorter than this is too generic to match against task
# text: a click on "a new tab" produced the key "a", which then injected a
# "clicking 'a' has failed" hint into EVERY task containing the letter a.
MIN_KEY_LEN = 3

# task_outcomes.note is one of these fixed phrases, never an action's result
# text (that can quote a window title, a message or on-screen words).
OUTCOME_NOTES = {
    ("open_app", True): "opened",
    ("open_app", False): "did not open",
    ("messaging", True): "sent",
    ("messaging", False): "did not send",
    ("clicking", True): "clicked",
    ("clicking", False): "click failed",
}

# Click rows are keyed "click:<action>" (counts per method); an action name
# never matches a task's words, so they give no hint. Rows from before that
# kept the target's first word ("click:settings"); they are never rewritten.
CLICK_SIGNATURE_ACTIONS = ("uia_click", "click_on_text", "click_nth")


# ============================================================
# OPERATIONAL HINTS
# ============================================================

class TaskMemory:
    def __init__(self, db_path=None):
        if db_path is None:
            from .config import memory_db_path

            db_path = memory_db_path()
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.execute("PRAGMA busy_timeout=3000")
        self._lock = threading.Lock()
        self._init()

    def _init(self):
        with self._lock:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS task_outcomes (
                    signature TEXT PRIMARY KEY,
                    category TEXT,
                    preferred_action TEXT,
                    success_count INTEGER DEFAULT 0,
                    fail_count INTEGER DEFAULT 0,
                    last_success INTEGER,
                    note TEXT,
                    updated TEXT
                )
            """)
            self.conn.commit()

    def _normalize(self, name):
        """Same normalization approach as Api._normalize_app_name -- strip
        punctuation/spaces/version suffixes so 'OBS Studio' and 'obs64'
        (or 'Cheese' vs any future recipient) collapse to comparable keys."""
        n = (name or "").lower().strip()
        n = re.sub(r"[^a-z0-9\s]", "", n)
        n = re.sub(r"\d+$", "", n).strip()
        n = re.sub(r"\s+", "", n)
        return n

    def build_signature(self, action, parameter):
        """Turn a specific action call into a generalized pattern key.
        Deliberately generic where the SPECIFIC value doesn't matter for
        the strategy (e.g. WHO you message on Discord doesn't change
        whether quick_message works), but specific where it does (e.g.
        WHICH app you're trying to open matters a lot)."""
        param = parameter or ""

        if action in ("open_app", "switch_app"):
            target = self._normalize(param)
            if len(target) < MIN_KEY_LEN:
                return None
            return f"open:{target}", "open_app"

        if action == "quick_message":
            parts = param.split("|", 2)
            app = self._normalize(parts[0]) if parts else ""
            if len(app) < MIN_KEY_LEN:
                return None
            return f"message:{app}", "messaging"

        if action in CLICK_SIGNATURE_ACTIONS:
            # The click method only: a word of the target can be a
            # contact's name or other on-screen content.
            return f"click:{action}", "clicking"

        if action == "browser_search" or action == "browser_navigate":
            return None  # too variable to be worth pattern-caching

        return None  # most actions (run_command, write_file, etc) are
        # inherently task-specific -- not worth caching

    def record(self, action, parameter, success):
        result = self.build_signature(action, parameter)
        if not result:
            return
        signature, category = result
        note = OUTCOME_NOTES[(category, bool(success))]

        with self._lock:
            row = self.conn.execute(
                "SELECT success_count, fail_count FROM task_outcomes WHERE signature=?",
                (signature,),
            ).fetchone()

            if row:
                sc, fc = row
                sc += 1 if success else 0
                fc += 0 if success else 1
                self.conn.execute(
                    """UPDATE task_outcomes
                       SET success_count=?, fail_count=?, last_success=?,
                           preferred_action=?, note=?, updated=?
                       WHERE signature=?""",
                    (
                        sc,
                        fc,
                        int(success),
                        action,
                        note,
                        datetime.now().isoformat(),
                        signature,
                    ),
                )
            else:
                self.conn.execute(
                    """INSERT INTO task_outcomes
                       (signature, category, preferred_action, success_count,
                        fail_count, last_success, note, updated)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        signature,
                        category,
                        action,
                        1 if success else 0,
                        0 if success else 1,
                        int(success),
                        note,
                        datetime.now().isoformat(),
                    ),
                )
            self.conn.commit()

    @staticmethod
    def _key_in_task(key, task_lower):
        """Does this signature key actually appear in the task, as a WORD?

        The old test stripped all whitespace from the task and asked
        `key in task` -- so 'code' matched "de*code* this base64 string' and
        injected a bogus "you've tried to open 'code' before and it FAILED"
        hint. Hints are presented to the model as authoritative learned
        experience, so a false match doesn't just add noise, it actively
        misleads."""
        if len(key) < MIN_KEY_LEN:
            return False
        # Compare against the task's words with punctuation stripped, so
        # "discord." and "discord," still match, but "decode" does not.
        words = re.findall(r"[a-z0-9]+", task_lower)
        if key in words:
            return True
        # Multi-word app names collapse to one key ("applemusic"); match them
        # against adjacent word pairs/triples rather than the whole string.
        for n in (2, 3):
            for i in range(len(words) - n + 1):
                if "".join(words[i : i + n]) == key:
                    return True
        return False

    def get_hints_for_task(self, task_text, limit=5):
        """Scan stored signatures against the current task's text and
        return short, directive hint lines for the system prompt -- known
        failures get flagged so they're not re-investigated; known
        successful strategies get suggested so they're reused."""
        task_lower = (task_text or "").lower()
        with self._lock:
            rows = self.conn.execute(
                "SELECT signature, category, preferred_action, success_count, "
                "fail_count, last_success, note FROM task_outcomes"
            ).fetchall()

        hints = []
        for signature, category, action, sc, fc, last_success, note in rows:
            key = signature.split(":", 1)[-1]
            if not self._key_in_task(key, task_lower):
                continue

            if category == "open_app" and fc > 0 and sc == 0:
                # Never "don't try": a stored failure can be wrong or out of
                # date, and without a new try no success could ever clear it.
                hints.append(
                    f"- Opening '{key}' FAILED every time ({note or 'not found on this system'})"
                    f", but that may be out of date: to open it, call open_app once. If it "
                    f"fails again, report that; don't investigate."
                )
            elif category == "messaging" and sc > 0:
                hints.append(
                    f"- For messaging on '{key}', {action} has worked successfully "
                    f"before ({sc} time{'s' if sc != 1 else ''}). Prefer it over "
                    f"manual UIA/OCR hunting."
                )
            elif category == "clicking" and fc > sc and fc >= 2:
                hints.append(
                    f"- Clicking '{key}' via OCR/UIA has failed more than it's "
                    f"succeeded. Consider verifying with read_screen_text first."
                )

            if len(hints) >= limit:
                break

        return hints


# ============================================================
# TASK STORE
# ============================================================

# core/task_store.py — persistent TASK memory (design doc #2), distinct from
# both conversational memory (core/memory.py) and pattern-outcome memory
# (core/task_memory.py). This is: "what multi-phase goals exist, how far did
# each get, and can it be resumed."
#
# A TaskRecord stores the goal, the full plan DAG (with per-node statuses and
# results), outputs, and files created. It is saved after EVERY node
# transition, so if MistAI crashes mid-goal the record is still on disk with
# status 'running' -- "Mist, resume PortfolioSite" picks it back up.
#
# Same SQLite file as the rest of MistAI's memory (established pattern:
# core/task_memory.py already opens its own connection to it).

# ============================================================
# RESUMABLE STATUSES
# ============================================================

RESUMABLE_STATUSES = ("paused", "running", "failed", "partial")


# ============================================================
# TASK RECORD
# ============================================================

class TaskRecord:
    def __init__(
        self,
        task_id,
        name,
        goal,
        plan,
        status="running",
        outputs=None,
        files_created=None,
        created=None,
        updated=None,
        last_error="",
    ):
        self.task_id = task_id
        self.name = name
        self.goal = goal
        self.plan = plan or {}  # serialized Plan DAG
        self.status = status  # running|paused|completed|failed|partial
        self.outputs = outputs or {}  # node_id -> result summary
        self.files_created = files_created or []
        self.created = created or datetime.now().isoformat()
        self.updated = updated or self.created
        self.last_error = last_error

    def __repr__(self):
        return f"TaskRecord({self.task_id}, {self.status})"


# ============================================================
# TASK NAME SLUGS
# ============================================================

def _slug(name):
    s = re.sub(r"[^a-z0-9]+", "", (name or "").lower())
    return s[:40] or "task"


def _norm(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


# ============================================================
# RESUMABLE TASKS
# ============================================================

class TaskStore:
    def __init__(self, db_path=None):
        if db_path is None:
            from .config import memory_db_path

            db_path = memory_db_path()
        parent = os.path.dirname(db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self.conn.execute("PRAGMA busy_timeout=3000")
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    name TEXT,
                    goal TEXT,
                    plan_json TEXT,
                    status TEXT,
                    outputs_json TEXT,
                    files_json TEXT,
                    created TEXT,
                    updated TEXT,
                    last_error TEXT
                )
            """)
            self.conn.commit()

    # -- CRUD ----------------------------------------------------------------

    def create(self, name, goal, plan_dict):
        base = _slug(name)
        task_id = base
        with self._lock:
            i = 2
            while self.conn.execute(
                "SELECT 1 FROM tasks WHERE task_id=?", (task_id,)
            ).fetchone():
                task_id = f"{base}{i}"
                i += 1
        rec = TaskRecord(task_id, name, goal, plan_dict)
        self.save(rec)
        return rec

    def save(self, rec):
        rec.updated = datetime.now().isoformat()
        with self._lock:
            self.conn.execute(
                """INSERT INTO tasks
                   (task_id,name,goal,plan_json,status,outputs_json,files_json,
                    created,updated,last_error)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(task_id) DO UPDATE SET
                     name=excluded.name, goal=excluded.goal,
                     plan_json=excluded.plan_json, status=excluded.status,
                     outputs_json=excluded.outputs_json,
                     files_json=excluded.files_json,
                     updated=excluded.updated, last_error=excluded.last_error""",
                (
                    rec.task_id,
                    rec.name,
                    rec.goal,
                    json.dumps(rec.plan),
                    rec.status,
                    json.dumps(rec.outputs),
                    json.dumps(rec.files_created),
                    rec.created,
                    rec.updated,
                    rec.last_error,
                ),
            )
            self.conn.commit()

    def get(self, task_id):
        with self._lock:
            row = self.conn.execute(
                "SELECT task_id,name,goal,plan_json,status,outputs_json,"
                "files_json,created,updated,last_error FROM tasks WHERE task_id=?",
                (task_id,),
            ).fetchone()
        return self._row_to_record(row) if row else None

    def list(self, status=None, limit=10):
        q = (
            "SELECT task_id,name,goal,plan_json,status,outputs_json,files_json,"
            "created,updated,last_error FROM tasks"
        )
        args = ()
        if status:
            q += " WHERE status=?"
            args = (status,)
        q += " ORDER BY updated DESC LIMIT ?"
        args = args + (limit,)
        with self._lock:
            rows = self.conn.execute(q, args).fetchall()
        return [self._row_to_record(r) for r in rows]

    # -- Resume lookup -------------------------------------------------------

    def find_resumable(self, query):
        """Fuzzy-match a spoken/typed name ("resume PortfolioSite",
        "resume portfolio") against saved tasks. Prefers paused > running >
        failed/partial, then most recently updated."""
        qn = _norm(query)
        if not qn:
            return None
        with self._lock:
            rows = self.conn.execute(
                "SELECT task_id,name,goal,plan_json,status,outputs_json,"
                "files_json,created,updated,last_error FROM tasks "
                f"WHERE status IN ({','.join('?' * len(RESUMABLE_STATUSES))}) "
                "ORDER BY updated DESC LIMIT 25",
                RESUMABLE_STATUSES,
            ).fetchall()

        pref = {"paused": 0, "running": 1, "failed": 2, "partial": 2}
        best, best_key = None, None
        for row in rows:
            rec = self._row_to_record(row)
            idn, namen = _norm(rec.task_id), _norm(rec.name)
            if qn == idn or qn == namen:
                score = 100
            elif qn in idn or qn in namen or idn in qn:
                score = 90
            else:
                score = int(
                    max(
                        difflib.SequenceMatcher(None, qn, idn).ratio(),
                        difflib.SequenceMatcher(None, qn, namen).ratio(),
                    )
                    * 100
                )
            if score < 60:
                continue
            key = (-score, pref.get(rec.status, 3))  # updated DESC already ordered
            if best_key is None or key < best_key:
                best, best_key = rec, key
        return best

    # -- Internals -----------------------------------------------------------

    @staticmethod
    def _row_to_record(row):
        (
            task_id,
            name,
            goal,
            plan_json,
            status,
            outputs_json,
            files_json,
            created,
            updated,
            last_error,
        ) = row

        def _load(s, default):
            try:
                return json.loads(s) if s else default
            except Exception:
                return default

        return TaskRecord(
            task_id,
            name,
            goal,
            _load(plan_json, {}),
            status,
            _load(outputs_json, {}),
            _load(files_json, []),
            created,
            updated,
            last_error or "",
        )
