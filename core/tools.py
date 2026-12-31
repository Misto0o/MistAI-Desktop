"""
core/tools.py — tool metadata registry (design doc #5) + learned
reliability (design doc #7, simple statistics, no ML).

Every action in Api._exec_sync gets a ToolSpec describing:
- destructive / reversible / requires_confirmation / requires_focus
- expected_runtime + settle time (replaces AgentLoop._smart_settle's table)
- base_reliability and a base confidence for successful runs
- categories, fallback_tools (drives the Executor's escalation chain)
- verifier (+ static verifier_arg) -- see core/verify.py

reliability(name) blends the spec's prior with the OBSERVED success rate
from the existing `actions` table in memory.db (which AgentLoop has been
writing all along) -- so the numbers get better the more MistAI runs,
with zero schema changes and zero new writes.
"""

import os
import re
import sqlite3
import threading
from dataclasses import dataclass, field

# PowerShell/cmd verbs that destroy or overwrite data. They count ANYWHERE in a
# command as a whole token (see command_is_mutating): inside { } script blocks,
# ( ) and $( ) sub-expressions, loops and quoted strings, which PowerShell can
# run as well. A confirmation beats a miss, so `Get-Help Remove-Item` asks too.
# Aliases matter too -- `ri` IS Remove-Item.
MUTATING_COMMAND_VERBS = (
    # delete
    "remove-item",
    "ri",
    "rd",
    "rmdir",
    "del",
    "erase",
    "rm",
    "clear-content",
    "clc",
    "clear-recyclebin",
    "remove-itemproperty",
    # overwrite in place
    "set-content",
    "sc",
    "out-file",
    "add-content",
    "set-itemproperty",
    "sp",
    "new-itemproperty",
    "copy-item",
    "copy",
    "cp",
    "xcopy",
    "robocopy",
    # move / rename (destructive with -Force, and not undoable)
    "move-item",
    "mi",
    "move",
    "rename-item",
    "rni",
    "ren",
    # disk / process / power
    "format-volume",
    "format",
    "clear-disk",
    "initialize-disk",
    "stop-process",
    "kill",
    "spps",
    "stop-computer",
    "restart-computer",
    "shutdown",
    "stop-service",
)

_MUTATING_VERB_SET = frozenset(MUTATING_COMMAND_VERBS)
_DYNAMIC_EVAL_TOKENS = frozenset({"invoke-expression", "iex"})
# A token ends at whitespace or a PowerShell/cmd operator or quote character.
_TOKEN_END_RX = re.compile(r"[\s;|&(){}\[\],=+'\"`<>@$!]+")
_PATH_SEP_RX = re.compile(r"[\\/]")
_PROGRAM_EXT_RX = re.compile(r"\.(?:exe|com|bat|cmd)$")
_REG_MUTATING_RX = re.compile(
    r"(?<![\w-])reg(?:\.exe)?\s+(?:add|delete|restore|load|unload|save)(?![\w-])",
    re.IGNORECASE,
)
# & applied to a string, a variable or an expression (what it runs is only known at
# run time); `& { ... }` script blocks are scanned like any other text.
_CALL_ON_VALUE_RX = re.compile(r"(?<!&)&\s*['\"$(]")
# .NET file-system calls: [IO.File]::Move, [System.IO.Directory]::Delete,
# New-Object System.IO.StreamWriter, and FileSystemInfo mutators on an object
# ((Get-Item x).Delete(), $_.MoveTo(...), `% Delete`).
_DOTNET_IO_RX = re.compile(r"\[\s*(?:system\s*\.\s*)?io\s*\.|(?<![\w.])system\.io\.", re.IGNORECASE)
_FS_MUTATOR_RX = re.compile(
    r"(?:\.|(?:^|[\s;|{(])(?:%|foreach-object)\s+(?:-membername\s+)?)"
    r"(?:delete|moveto|copyto)(?![\w-])",
    re.IGNORECASE,
)
_CMD_WRAPPER_RX = re.compile(
    r"(?:^|[;|&\r\n])\s*cmd(?:\.exe)?\s+/(?:c|k)\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_POWERSHELL_WRAPPER_RX = re.compile(
    r"(?:^|[;|&\r\n])\s*(?:powershell|pwsh)(?:\.exe)?\b.*?"
    r"\s-(?:command|c)\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# ------------------------------------------------------------
# More destroying commands (the guard audit's holes)
# ------------------------------------------------------------
# Cmdlet families that delete or clear (Remove-Partition, Clear-Item,
# Uninstall-Package...): any token with one of these prefixes, except the
# harmless Clear-Host. And commands that only destroy with a certain argument:
# git history/working-tree resets, uninstallers, -Force overwrites, download
# to a file, disk tools, and inline delete calls in python/node one-liners.
_MUTATING_PREFIXES = ("remove-", "uninstall-", "clear-")
_HARMLESS_PREFIXED = frozenset({"clear-host"})
_MUTATING_EXTRA_TOKENS = frozenset({
    "tee-object", "tee", "expand-archive", "-outfile", "sdelete", "sdelete64", "diskpart",
    "vssadmin", "bcdedit", "fsutil", "takeown", "mkfs",
})
GIT_DESTRUCTIVE_RX = re.compile(
    r"(?<![\w-])git(?:\.exe)?(?:\s+-C\s+(?:\"[^\"]*\"|'[^']*'|\S+))?\s+"
    r"(?:clean\b|reset\s+(?:.*\s)?--hard\b|checkout\s+(?:.*\s)?(?:--(?:\s|$)|-f\b|\.(?:\s|$))"
    r"|restore\b|rm\b|push\b.*\s(?:--force\b|-f\b|--mirror\b|--delete\b)|branch\s+-D\b"
    r"|stash\s+(?:drop|clear)\b|filter-branch\b|reflog\s+expire\b|gc\s+.*--prune\b"
    r"|worktree\s+remove\b|update-ref\s+-d\b)",
    re.IGNORECASE,
)
_ARG_MUTATING_RX = re.compile(
    r"(?<![\w-])(?:"
    r"(?:winget|choco|scoop|pip3?|npm|pnpm|yarn|dotnet|cargo|gem)(?:\.exe)?\s+(?:[^;|&]*\s)?(?:uninstall|remove)\b"
    r"|msiexec(?:\.exe)?\s+(?:[^;|&]*\s)?/x\b"
    r"|(?:new-item|ni)\s+[^;|&]*-force\b"
    r"|compress-archive\s+[^;|&]*-(?:force|update)\b"
    r"|(?:curl|wget)(?:\.exe)?\s+(?:[^;|&]*\s)?(?:-o|-O|--output)\b"
    r"|cipher(?:\.exe)?\s+[^;|&]*/w\b"
    r"|icacls(?:\.exe)?\s+[^;|&]*/(?:reset|remove|deny|grant|setowner|inheritance)\b"
    r"|wmic(?:\.exe)?\s+[^;|&]*\bdelete\b"
    r")",
    re.IGNORECASE,
)
_SCRIPT_DELETE_RX = re.compile(
    r"\b(?:shutil\.rmtree|shutil\.move|os\.(?:remove|unlink|rmdir|removedirs|replace)"
    r"|send2trash|rimraf|fs(?:\.promises)?\.(?:rm|rmSync|rmdir|rmdirSync|unlink|unlinkSync"
    r"|writeFile|writeFileSync))\b|\.(?:unlink|rmdir|rmtree|rmSync|rmdirSync|unlinkSync)\(",
    re.IGNORECASE,
)


def command_has_extra_mutation(command):
    """The holes the guard audit found in command_is_mutating's verb list."""
    raw = str(command or "")
    for tok in _command_tokens(raw):
        if tok in _MUTATING_EXTRA_TOKENS:
            return True
        if tok.startswith(_MUTATING_PREFIXES) and tok not in _HARMLESS_PREFIXED:
            return True
    return bool(GIT_DESTRUCTIVE_RX.search(raw) or _ARG_MUTATING_RX.search(raw)
                or _SCRIPT_DELETE_RX.search(raw))


# Click text / control names that need a confirmation: the ONE shared list
# (config RISKY CONTROLS), also used by the destructive guard.
from .config import RISKY_CONTROL_RX as _DANGEROUS_CLICK_TEXT_RX  # noqa: E402
from .config import is_risky_control, log_error  # noqa: E402
_DANGEROUS_HOTKEYS = {
    "alt+f4",
    "ctrl+w",
    "ctrl+shift+w",
    "alt+delete",
    "ctrl+alt+delete",
}


def _outside_quotes(command):
    """Return command text with quoted strings/comments blanked out.

    We need a deliberately small lexer here, not a PowerShell parser: it
    prevents labels and examples such as ``Get-Help Remove-Item`` from looking
    executable while still leaving statement separators and command names in
    place. Backtick escapes are PowerShell's in-string escape mechanism.
    """
    out = []
    quote = None
    i = 0
    text = command or ""
    while i < len(text):
        ch = text[i]
        if quote:
            out.append(" " if ch not in "\r\n" else ch)
            if ch == "`" and i + 1 < len(text):
                i += 1
                out.append(" " if text[i] not in "\r\n" else text[i])
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(" ")
        elif ch == "#":
            while i < len(text) and text[i] not in "\r\n":
                out.append(" ")
                i += 1
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _strip_outer_quotes(text):
    """Unwrap one shell payload quote pair without interpreting it."""
    text = (text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _command_tokens(text):
    """Lower-cased tokens of a command, quotes and comments included. A path
    token is reduced to its last segment and a program extension is dropped,
    so C:\\Windows\\System32\\robocopy.exe and Microsoft.PowerShell.Management\\
    Remove-Item count; a verb only inside a longer word or file name
    (copyright.txt, Format-Table, report-copy.docx) never does."""
    for tok in _TOKEN_END_RX.split(text.lower()):
        if tok:
            yield _PROGRAM_EXT_RX.sub("", _PATH_SEP_RX.split(tok)[-1])


def command_is_mutating(command, _depth=0):
    """Whether a shell command can overwrite, destroy, or alter state. Fails
    closed with one scan of the whole text (no PowerShell parser): mutating if a
    known verb is any token anywhere (script blocks, sub-expressions, loops and
    quoted strings included, since PowerShell can run those), iex/Invoke-Expression
    is used, & is applied to a string/variable/expression, a .NET System.IO call
    or FileSystemInfo mutator appears, `reg add|delete|...` runs, or output is
    redirected outside quotes (``Get-Date > status.txt``). A command made only of
    read-only verbs and arguments stays read-only.
    """
    raw = str(command or "")
    if ">" in _outside_quotes(raw):
        return True
    if command_has_extra_mutation(raw):
        return True
    for tok in _command_tokens(raw):
        if tok in _MUTATING_VERB_SET or tok in _DYNAMIC_EVAL_TOKENS:
            return True
    if (
        _REG_MUTATING_RX.search(raw)
        or _CALL_ON_VALUE_RX.search(raw)
        or _DOTNET_IO_RX.search(raw)
        or _FS_MUTATOR_RX.search(raw)
    ):
        return True

    # ``run_command`` accepts full shell wrappers too.  Inspect the payload
    # recursively rather than treating a quoted payload as documentation;
    # otherwise `cmd /c del ...` and `powershell -Command "Remove-Item ..."`
    # bypassed the confirmation gate.  A shallow cap prevents pathological
    # nested wrappers from consuming unbounded work.
    if _depth >= 3:
        return False
    for wrapper in (_CMD_WRAPPER_RX, _POWERSHELL_WRAPPER_RX):
        match = wrapper.search(raw)
        if match and command_is_mutating(_strip_outer_quotes(match.group(1)), _depth + 1):
            return True
    return False


# ============================================================
# RUN_COMMAND TIMEOUT AND PURPOSE
# ============================================================
# run_command's hard timeout: RUN_COMMAND_TIMEOUT_S unless the command starts
# with "[timeout=N]" (N seconds, capped at RUN_COMMAND_MAX_TIMEOUT_S). Asking
# for more than the default makes the step ask the user first (is_destructive),
# with the timeout stated on the confirm card. describe_command is the plain
# purpose the card shows: one fixed phrase per known verb (no model text).

RUN_COMMAND_TIMEOUT_S = 30
RUN_COMMAND_MAX_TIMEOUT_S = 120
_TIMEOUT_PREFIX_RX = re.compile(r"^\s*\[\s*timeout\s*=\s*(\d{1,5})\s*s?\s*\]\s*", re.I)
# "[in=folder]": the folder the command starts in (quotes allowed). Either
# prefix may come first. No prefix = the user's home folder, never MistAI's
# own launch folder (RUN_COMMAND START FOLDER below).
_IN_PREFIX_RX = re.compile(r"""^\s*\[\s*in\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\]]*?))\s*\]\s*""", re.I)


# Title: split a run_command parameter into its prefixes and the command
def command_options(param):
    """(timeout seconds, command without prefixes, asked timeout, folder
    text as written or "") for a run_command parameter."""
    text = str(param or "")
    asked, folder, timed = 0, "", False
    for _ in range(2):
        m = _TIMEOUT_PREFIX_RX.match(text)
        if m and not timed:
            asked, timed = int(m.group(1)), True
            text = text[m.end():]
            continue
        m = _IN_PREFIX_RX.match(text)
        if m and not folder:
            folder = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            text = text[m.end():]
            if folder:
                continue
        break
    secs = max(1, min(asked, RUN_COMMAND_MAX_TIMEOUT_S)) if timed else RUN_COMMAND_TIMEOUT_S
    return secs, text, asked, folder


def command_timeout(param):
    """(seconds, command without the prefixes, asked) for a run_command
    parameter. ``asked`` is the number the prefix asked for (0 = none).
    An [in=folder] prefix is removed too (command_options keeps it)."""
    secs, command, asked, _folder = command_options(param)
    return secs, command, asked


# ============================================================
# RUN_COMMAND START FOLDER
# ============================================================
# Every run_command is a new PowerShell process. It starts in the [in=folder]
# folder when one is given (placeholders, ~, %VAR%, $env:VAR and $HOME are
# expanded; a relative folder is taken from the home folder), else in the
# user's home folder. A folder that does not exist runs nothing.

# Title: expand ~, %VAR%, $env:VAR and $HOME in a path
def expand_shell_path(path):
    t = str(path or "").strip().strip('"\'')
    t = re.sub(r"(?i)\$env:(\w+)", lambda m: os.environ.get(m.group(1), m.group(0)), t)
    t = re.sub(r"(?i)\$home\b", lambda m: os.path.expanduser("~"), t)
    return os.path.expandvars(os.path.expanduser(t))


# Title: the folder a run_command parameter starts in, and any problem
def command_start_folder(param, resolve=None):
    """(absolute folder, problem): problem is "" or "missing" (the [in=]
    folder is not an existing folder). ``resolve`` expands {desktop}-style
    placeholders (Api._resolve_path_placeholders)."""
    home = os.path.expanduser("~")
    raw = command_options(param)[3]
    if not raw:
        return home, ""
    if callable(resolve):
        try:
            raw = resolve(raw)
        except Exception:
            pass
    path = expand_shell_path(raw)
    if not re.match(r"[A-Za-z]:|\\\\", path):
        path = os.path.join(home, path)
    path = os.path.normpath(path)
    return path, ("" if os.path.isdir(path) else "missing")


def command_wants_long_timeout(param):
    """The command asks for more than the default timeout (the user is asked)."""
    return command_timeout(param)[0] > RUN_COMMAND_TIMEOUT_S


# First matching verb wins; general Windows/PowerShell verbs only.
_PURPOSE_RULES = (
    # Hidden or sending forms first, so an upload is never called "open".
    (r"-e(?:nc|ncodedcommand|c)?\b|frombase64string", "run a hidden (encoded) command"),
    (r"(?:invoke-restmethod|invoke-webrequest|\birm\b|\biwr\b|\bcurl\b|\bwget\b|\bbitsadmin\b"
     r"|\bcertutil\b).*(?:-infile|-body|-method\s+(?:post|put|patch)|--data|--upload|-urlcache"
     r"|/transfer|\s-d\s|\s-f\s|\s-t\s)", "send or fetch data over the web"),
    (r"register-scheduledtask|\bschtasks\b|new-scheduledtask", "schedule something to run later"),
    (r"\b(?:pip3?|npm|yarn|pnpm|winget|choco|scoop|gem|cargo)\b.*\b(?:un)?install\b|\bmsiexec\b",
     "install or remove packages"),
    (r"\b(?:python3?|py|node|deno|ruby|perl)\b.*\s-(?:c|e)\b|\bmshta\b|\brundll32\b"
     r"|invoke-command|\[scriptblock\]", "run code"),
    (r"remove-item|\bdel\b|\berase\b|\brd\b|\brmdir\b|\brm\b", "delete files or folders"),
    (r"move-item|\bmove\b|\bmv\b|robocopy.*\/mov", "move files"),
    (r"rename-item|\bren\b|\brename\b", "rename something"),
    (r"copy-item|\bcopy\b|\bxcopy\b|\brobocopy\b|\bcp\b", "copy files"),
    (r"new-item|\bmkdir\b|\bmd\b", "create a file or folder"),
    (r"set-content|add-content|out-file|\s>{1,2}\s?", "write to a file"),
    (r"stop-process|\btaskkill\b|\bkill\b", "stop a running program"),
    (r"start-process|\bstart\b|invoke-item|\bii\b|\bexplorer(?:\.exe)?\b|https?://",
     "open an app, file or web page"),
    (r"\b(?:pip|npm|yarn|pnpm|winget|choco)\b.*\b(?:un)?install\b", "install or remove packages"),
    (r"\bgit\b", "run a git command"),
    (r"invoke-webrequest|invoke-restmethod|\bcurl\b|\bwget\b", "download from the web"),
    (r"set-itemproperty|new-itemproperty|\breg\b", "change a setting"),
    (r"get-childitem|\bdir\b|\bls\b|test-path", "look at files and folders"),
    (r"get-content|\btype\b|\bcat\b|select-string", "read a file"),
    (r"get-process|get-service|tasklist", "check running programs"),
    (r"\bpython\b|\bnode\b|\.ps1\b|\.bat\b|\.cmd\b", "run a script"),
)


# Title: every purpose found in a command, quoted parts included
def command_purposes(command):
    text = str(command or "").lower()
    return [purpose for rx, purpose in _PURPOSE_RULES if re.search(rx, text)]


def describe_command(command):
    """The plain purpose of a shell command for the confirm card, e.g.
    "delete files or folders"; "run a PowerShell command" when unknown."""
    text = _outside_quotes(str(command or "")).lower()
    for rx, purpose in _PURPOSE_RULES:
        if re.search(rx, text):
            return purpose
    return "run a PowerShell command"


def short_command(command, limit=90):
    """One line of the command for the confirm card, cut at a word."""
    text = " ".join(str(command or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0] or text[: limit - 1]
    return cut.rstrip() + "…"


# Commands that open something (an app, a file, a folder or a URL) by the
# shell's own open verbs, or a URL / shell: folder given as the command: the
# done check wants a later look at the screen or the open apps, like any
# other unobserved command (agent.py, DONE CHECK). No app names: running a
# program by its bare name is not recognised (a limit, not a list to grow).
_OPENS_RX = re.compile(
    r"(?:^|[;|&(])\s*(?:start-process|start|saps|invoke-item|ii|explorer(?:\.exe)?)(?=\s|$)"
    r"|(?:^|[;|&(])\s*(?:[a-z][a-z0-9+.-]*://|shell:)",
    re.I)


def command_opens_something(command):
    """Whether a shell command (outside quotes) opens an app, file, folder or
    web page with an open verb, or is itself a URL / shell: folder."""
    return bool(_OPENS_RX.search(_outside_quotes(str(command or ""))))


# ============================================================
# RUN_COMMAND READ-ONLY ALLOWLIST
# ============================================================
# run_command runs with no question only when the whole command is on this
# small allowlist (and the old mutating checks above find nothing): listing,
# reading, git status/log/diff and version checks. Two tiers:
#   plain = listing and metadata (Get-ChildItem, Test-Path, Get-Location...),
#           version checks; the only commands a task that has taken in outside
#           text (config UNTRUSTED CONTEXT FLAG) still runs without a question.
#   read  = plain + reading contents (Get-Content, Select-String), git
#           status/log/diff/show, processes and services.
# Anything else asks first (the confirm card shows it, cut to 300 chars).
# Fails closed: one statement, filters after "|" only, no sub-expressions,
# script blocks, redirection, call operators, variables other than $env:X /
# $HOME / $PWD, URLs, UNC paths or non-file drives (env:, HKLM:, cert:...).
_RO_PLAIN_SOURCES = frozenset({
    "get-childitem", "gci", "dir", "ls", "get-location", "gl", "pwd", "test-path",
    "get-date", "resolve-path", "split-path", "get-item", "gi",
})
_RO_READ_SOURCES = _RO_PLAIN_SOURCES | frozenset({
    "get-content", "gc", "cat", "type", "select-string", "sls", "findstr",
    "get-process", "gps", "ps", "get-service", "gsv", "get-filehash",
    "get-itemproperty", "gp", "get-computerinfo", "get-volume",
    "get-psdrive", "gdr", "get-command", "gcm", "get-netipaddress",
    "echo", "write-output",
    # (ipconfig, tasklist, hostname, whoami: _ro_native_tier, with their argument limits)
})
_RO_PLAIN_FILTERS = frozenset({
    "select-object", "select", "sort-object", "sort", "measure-object", "measure",
    "format-table", "ft", "format-list", "fl", "format-wide", "fw", "out-string",
    "where-object", "where", "group-object", "group", "convertto-json", "convertto-csv",
    "get-unique",
})
_RO_READ_FILTERS = _RO_PLAIN_FILTERS | frozenset({"select-string", "sls", "findstr"})
# Version checks: a known tool name and one version flag, nothing else.
_RO_VERSION_TOOLS = frozenset({
    "python", "python3", "py", "pip", "pip3", "node", "npm", "npx", "yarn", "pnpm", "git",
    "java", "javac", "dotnet", "go", "rustc", "cargo", "code", "winget", "deno", "bun",
    "ruby", "gem", "perl", "php", "gcc", "cmake", "docker", "choco", "scoop", "tsc",
})
_RO_VERSION_FLAGS = frozenset({"--version", "-v", "-V", "version", "-version"})
# git subcommands that only read (the repository's own config still applies:
# a known limit). Per-subcommand allowed arguments where a bare word would
# change something (git branch NAME creates a branch).
_RO_GIT_READ = frozenset({"status", "log", "diff", "show", "branch", "remote", "rev-parse",
                          "describe", "shortlog", "ls-files", "blame"})
_RO_GIT_ONLY_ARGS = {
    "branch": frozenset({"-a", "-r", "-v", "-vv", "--list", "--show-current", "--all",
                         "--remotes", "--merged", "--no-merged", "--verbose"}),
    "remote": frozenset({"-v", "--verbose"}),
}
_RO_GIT_BAD_ARG_RX = re.compile(r"^--(?:output|ext-diff|textconv|exec|upload-pack|open-files)",
                                re.I)
# Anywhere in the raw text: newlines, escapes, sub-expressions, URLs, and the
# typographic quotes PowerShell also accepts as quotes (‘ ’ ‚ ‛ “ ” „), which
# the quote-aware checks below do not know: a ; or | they wrap could run.
_RO_RAW_BAD_RX = re.compile("[\\r\\n`\u2018\u2019\u201a\u201b\u201c\u201d\u201e]"
                            r"|\$\(|@\(|\$\{|://")
# An argument that writes a file (or names an output target): -o, --output,
# -OutFile / -OutVariable style, /out:, --log-file. Asked, never allowlisted.
_RO_WRITE_ARG_RX = re.compile(r"^(?:-o(?:[=:].*)?|--?out[\w-]*(?:[=:].*)?|--?log-?file\b.*"
                              r"|/(?:out|output|log)(?::.*)?)$", re.I)
# Outside quotes: statement separators, redirection, grouping, script blocks.
_RO_OUTSIDE_BAD_RX = re.compile(r"[;&<>(){}\[\]]")
# A $ that is not $env:NAME, $HOME or $PWD.
_RO_BAD_VAR_RX = re.compile(r"\$(?!(?:env:[A-Za-z_]\w*|home|pwd)(?![\w:]))", re.I)
# A drive that is not one letter (env:, variable:, HKLM:, cert:, function:...)
# or a UNC / network path (\\server\share sends the Windows sign-in).
_RO_BAD_PATH_RX = re.compile(r"^(?:[a-z][a-z0-9_]+:|\\\\|//)", re.I)
_RO_BAD_PARAM_RX = re.compile(r"^-(?:computername|cn|credential|session)$", re.I)


# Title: split a command into tokens, honouring quotes
def _ro_tokens(segment):
    """Whitespace-separated tokens of one pipeline segment, with quoted parts
    kept together and their quotes removed; None when a quote is left open."""
    tokens, cur, quote, quoted = [], [], None, False
    for ch in segment:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in ("'", '"'):
            quote, quoted = ch, True
        elif ch.isspace():
            if cur or quoted:
                tokens.append("".join(cur))
            cur, quoted = [], False
        else:
            cur.append(ch)
    if quote:
        return None
    if cur or quoted:
        tokens.append("".join(cur))
    return tokens


# Title: split a command into pipeline segments, honouring quotes
def _ro_segments(command):
    """The command's "|"-separated segments (pipes inside quotes kept)."""
    masked = _outside_quotes(command)
    parts, start = [], 0
    for i, ch in enumerate(masked):
        if ch == "|":
            parts.append(command[start:i])
            start = i + 1
    parts.append(command[start:])
    return parts


# Title: whether one command's arguments are all plain local values
def _ro_args_ok(args):
    """No argument names a non-file drive, a network path or a remote
    computer; no argument starts another command."""
    for a in args:
        if _RO_BAD_PATH_RX.match(a) or _RO_BAD_PARAM_RX.match(a) or _RO_WRITE_ARG_RX.match(a):
            return False
    return True


# Title: the tier of a native (non-cmdlet) read-only command, or ""
def _ro_native_tier(name, args):
    """git read subcommands = read; a known tool's version flag = plain;
    ipconfig (no args or /all), tasklist (local), hostname/whoami = read."""
    if name in ("git", "git.exe"):
        if len(args) == 1 and args[0] in _RO_VERSION_FLAGS:
            return "plain"
        if not args or args[0].lower() not in _RO_GIT_READ:
            return ""
        sub, rest = args[0].lower(), args[1:]
        if any(_RO_GIT_BAD_ARG_RX.match(a) for a in rest):
            return ""
        only = _RO_GIT_ONLY_ARGS.get(sub)
        if only is not None and any(a not in only for a in rest):
            return ""
        return "read"
    base = name[:-4] if name.endswith(".exe") else name
    if base in _RO_VERSION_TOOLS and len(args) == 1 and args[0] in _RO_VERSION_FLAGS:
        return "plain"
    if base == "ipconfig":
        return "read" if not args or [a.lower() for a in args] == ["/all"] else ""
    if base == "tasklist":
        return "" if any(a.lower() in ("/s", "/u", "/p") for a in args) else "read"
    if base == "hostname":
        return "" if args else "read"
    if base == "whoami":
        return "read"
    return ""


# Pure arithmetic: numbers, operators, parentheses and [math]:: functions.
_RO_MATH_RX = re.compile(r"^(?:\[math\]::[a-z]+|[0-9\s.+\-*/%(),])+$", re.I)
# (an allowlisted command).Property -- e.g. (Get-ChildItem x -File).Count
_RO_PROPERTY_RX = re.compile(r"^\((?P<inner>[^()]+)\)(?:\.[a-z_]\w*)+$", re.I)


# Title: the read-only tier of a run_command command, or ""
def command_read_only_tier(command):
    """"plain" (listing/metadata/version checks, arithmetic), "read" (also
    reads file contents, git status/log/diff, processes) or "" (not on the
    allowlist: the user is asked). The [timeout=N] prefix must already be
    removed."""
    raw = str(command or "").strip()
    if not raw or len(raw) > 1000:
        return ""
    if _RO_MATH_RX.match(raw) and re.search(r"\d", raw):
        return "plain"
    prop = _RO_PROPERTY_RX.match(raw)
    if prop:
        return command_read_only_tier(prop.group("inner"))
    if _RO_RAW_BAD_RX.search(raw) or _RO_BAD_VAR_RX.search(raw):
        return ""
    if _RO_OUTSIDE_BAD_RX.search(_outside_quotes(raw)):
        return ""
    tier = "plain"
    for i, segment in enumerate(_ro_segments(raw)):
        tokens = _ro_tokens(segment)
        if not tokens:
            return ""
        name, args = tokens[0].lower(), tokens[1:]
        if not re.match(r"^[a-z][a-z0-9.-]*$", name) or segment.lstrip()[:1] in ("'", '"'):
            return ""
        if not _ro_args_ok(args):
            return ""
        if i == 0:
            if name in _RO_PLAIN_SOURCES:
                continue
            if name in _RO_READ_SOURCES:
                tier = "read"
                continue
            native = _ro_native_tier(name, args)
            if not native:
                return ""
            if native == "read":
                tier = "read"
            continue
        if name in _RO_PLAIN_FILTERS:
            continue
        if name in _RO_READ_FILTERS:
            tier = "read"
            continue
        return ""
    return tier


# Title: whether run_command must ask before running a command
def command_needs_question(param, untrusted=False):
    """True unless the command is on the read-only allowlist and nothing
    mutating was found: any tier when the task is clean, only the plain tier
    when the task has taken in outside text. A longer timeout always asks."""
    _secs, command, _asked = command_timeout(param)
    if command_is_mutating(command) or command_wants_long_timeout(param):
        return True
    tier = command_read_only_tier(command)
    if untrusted:
        return tier != "plain"
    return not tier


# ============================================================
# FILE WRITE TARGETS
# ============================================================
# write_file / patch_file / patch_json / save_file_as: where a write lands.
# Refused outright (BLOCKED, nothing written) unless the user's own request
# names the file and then confirms: the Startup folders, system folders
# (Windows, Program Files) and program/script files. Asked: overwriting an
# existing file, any path outside the user's work folders (Documents,
# Desktop, Downloads, the open project), and every write while the task has
# taken in outside text. A new file inside a work folder runs with no question.
FILE_WRITE_ACTIONS = ("write_file", "patch_json", "patch_file", "save_file_as")
WRITE_EXEC_EXTS = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".lnk", ".dll",
    # the same kind of file under another name
    ".com", ".scr", ".pif", ".cpl", ".msi", ".hta", ".vbe", ".jse", ".wsf", ".wsh",
    ".psm1", ".psd1", ".reg", ".url", ".ps1xml", ".psc1", ".cdxml", ".ws", ".wsc", ".sct",
    ".msc", ".msp", ".mst", ".jar", ".jnlp", ".inf", ".scf", ".chm", ".sys", ".ocx", ".drv",
    ".xll", ".application", ".appref-ms", ".appinstaller", ".appx", ".msix", ".gadget",
    ".settingcontent-ms", ".library-ms", ".search-ms", ".searchconnector-ms", ".diagcab",
})
# Files Windows reads by name to style or start a folder or drive.
_SPECIAL_FILE_NAMES = frozenset({"desktop.ini", "autorun.inf"})
_DEVICE_NAME_RX = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9\u00b9\u00b2\u00b3])"
                             r"\s*(?:\.|$)", re.I)
_STARTUP_RX = re.compile(r"[\\/]start menu[\\/]programs[\\/]startup(?:[\\/]|$)", re.I)
WRITE_PROBLEM_TEXT = {
    "startup": "the Startup folder (files there run when Windows starts)",
    "system": "a Windows system folder",
    "executable": "a program or script file",
    "disguised": "a file name that hides what the file really is",
}


# Title: the normalised absolute form of a path for comparisons
def _norm_path(path):
    p = os.path.expandvars(os.path.expanduser(str(path or "").strip().strip('"')))
    try:
        p = os.path.realpath(os.path.abspath(p))
    except (OSError, ValueError):
        p = os.path.abspath(p)
    return os.path.normcase(p)


# Title: whether a path is a folder or inside it
def path_within(path, folder):
    """True when ``path`` is ``folder`` or anything inside it."""
    if not folder:
        return False
    p, f = _norm_path(path), _norm_path(folder)
    try:
        return os.path.commonpath([p, f]) == f
    except ValueError:            # another drive
        return False


# Title: the system folders no write may go into
def system_folders():
    """%WINDIR% and the Program Files folders (from the environment)."""
    out = []
    for var in ("WINDIR", "SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        v = os.environ.get(var)
        if v and v not in out:
            out.append(v)
    return out


# Title: whether a path is written so that Windows reads it differently
def disguised_path(path):
    """True for the tricks that make a path look like something else: a
    stream ("a.bat::$DATA" writes a.bat), a \\\\?\\ or \\\\.\\ prefix (skips the
    normal clean-up), an admin share (\\\\pc\\c$\\Windows), a device name
    (NUL.txt), invisible or text-reversing characters, and a folder or name
    ending in a dot or space (Windows drops it)."""
    import unicodedata

    text = os.path.expandvars(os.path.expanduser(str(path or "").strip().strip('"')))
    text = text.replace("/", "\\")
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text):
        return True
    if re.match(r"\\\\[?.]\\|\\\?\?\\|\\\\[^\\]+\\[^\\]*\$(?:\\|$)", text):
        return True
    rest = re.sub(r"^[A-Za-z]:", "", text)
    if ":" in rest:
        return True
    return any(_DEVICE_NAME_RX.match(part) or (part.strip(".") and part != part.rstrip(". "))
               for part in rest.split("\\") if part)


# Title: why a write target is never written without the user naming it
def write_target_problem(path):
    """"disguised", "startup", "system", "executable" or "" for a file path."""
    if disguised_path(path):
        return "disguised"
    p = _norm_path(path)
    if _STARTUP_RX.search(p):
        return "startup"
    if any(path_within(p, f) for f in system_folders()):
        return "system"
    name = os.path.basename(p).lower()
    if (os.path.splitext(name)[1] in WRITE_EXEC_EXTS or name in _SPECIAL_FILE_NAMES
            or name in WRITE_EXEC_EXTS):
        return "executable"
    return ""


# Title: whether the user's own request names the file being written
def user_named_file(path, request):
    """True when the user's request contains the target's file name (with
    its extension), compared without case."""
    name = os.path.basename(str(path or "").strip().strip('"').rstrip("\\/"))
    return bool(name) and "." in name and name.lower() in str(request or "").lower()


# What the user calls a file, by extension (user_asked_new_file).
_FILE_KIND_WORDS = {
    ".html": r"html|web ?page|web ?site", ".htm": r"html|web ?page|web ?site",
    ".txt": r"text|txt|notes?|list|summary|report|story|essay|poem|letter|recipe|file|document",
    ".md": r"markdown|md|notes?|list|summary|report|story|essay|poem|letter|recipe|file|document",
    ".csv": r"csv|spreadsheet|table", ".json": r"json", ".css": r"css|style ?sheet",
}
_CREATE_VERB = (r"(?:make|create|write|save|put|store|export|generate|build|draft|"
                r"produce|type up|jot down)")
_NEGATED_CREATE_RX = re.compile(r"\b(?:don'?t|do not|never|without)\s+(?:\w+\s+){0,2}?"
                                r"(?:mak|creat|writ|sav|put|stor|export|generat|build|"
                                r"turn|convert|transform)", re.I)
# "turn that summary into an html page": asks for one new page, wherever in the
# user's folders it goes. Pages only: "turn that into a list" may mean the chat.
_CONVERT_VERB = r"(?:turn|convert|transform|make)"
_TO_PAGE_RX = re.compile(
    rf"\b{_CONVERT_VERB}\s+(?:this|that|it|the|my|your)\b[^.?!]{{0,80}}?\binto\s+"
    rf"(?:(?:an?|the|one|my)\s+)?(?:\w+\s+){{0,2}}?(?:{_FILE_KIND_WORDS['.html']})\b", re.I)
_USER_FOLDER_WORDS = ("desktop", "documents", "downloads")


# Title: whether the user's own words ask for this new file
def user_asked_new_file(path, request):
    """True when the user's own request asks to create a file and matches this
    one: the folder it names (if any) holds it, and it names the file or, with
    the folder named, its kind ("a summary to my desktop"), or asks to turn
    something into a page (a page file, no folder needed). Judged from the
    user's words only, never a plan or a page. Doubt = False (it asks)."""
    text = " ".join(str(request or "").lower().split())
    name = os.path.basename(str(path or "").strip().strip('"'))
    ext = os.path.splitext(name)[1].lower()
    if (not text or not ext or name.startswith(".") or ":" in name
            or write_target_problem(path)):
        return False
    to_page = ext in LOCAL_PAGE_EXTS and bool(_TO_PAGE_RX.search(text))
    if _NEGATED_CREATE_RX.search(text) or not (
            to_page or re.search(rf"\b{_CREATE_VERB}\b", text)):
        return False
    folders = [w for w in _USER_FOLDER_WORDS
               if re.search(rf"\b(?:to|on|in|into|onto|under|my|the)\s+(?:my\s+|the\s+)?{w}\b", text)]
    parts = os.path.dirname(_norm_path(path)).lower().replace("/", "\\").split("\\")
    if folders and not any(w in parts for w in folders):
        return False
    if re.search(r"(?<![\w.\-])" + re.escape(name.lower()) + r"(?![\w\-])", text):
        return True
    if to_page:
        # A request that names a page file means that one, not another.
        return not re.search(r"[\w\-]\.html?\b", text)
    kinds = _FILE_KIND_WORDS.get(ext)
    return bool(folders and kinds
                and re.search(rf"\b{_CREATE_VERB}\b.{{0,80}}?\b(?:{kinds})\b", text))


# Title: the path a file-write action's parameter names
def write_target(action, parameter):
    """The path part of a write action's parameter ("" when none)."""
    path = str(parameter or "").split("|||", 1)[0].strip()
    if action == "save_file_as":
        path = path.strip('"').strip()
    return path


# Title: what a file write needs: run, ask (with why) or refuse (with why)
def write_verdict(path, work_dirs=(), untrusted=False, exists=False, request=""):
    """("refuse", problem) | ("ask", reason) | ("ok", ""). reason in
    "startup"/"system"/"executable" (named by the user), "overwrite",
    "untrusted", "outside"."""
    problem = write_target_problem(path)
    if problem == "disguised":
        return "refuse", problem         # even when named: no ordinary request needs one
    if problem:
        return ("ask", problem) if user_named_file(path, request) else ("refuse", problem)
    if exists:
        return "ask", "overwrite"
    if untrusted:
        return "ask", "untrusted"
    if not any(path_within(path, d) for d in (work_dirs or ()) if d):
        return "ask", "outside"
    return "ok", ""


# ============================================================
# COMMANDS THAT ONLY WRITE A TEXT FILE
# ============================================================
# A run_command whose one effect is writing text it carries itself: write_file
# does that with the file rules above, so the loop sends it back once.
_HERE_STRING_RX = re.compile(r"@(['\"])[ \t]*\r?\n.*?\r?\n\1@", re.S)
_TEXT_WRITER_RX = re.compile(
    r"\b(?:set-content|out-file)\b|\[(?:system\.)?io\.file\]::writealltext\s*\(|(?<![\d&>])>(?!>)", re.I)
_LITERAL_TO_FILE_RX = re.compile(
    r"(?:^|[;\n=(])\s*(?:(?:echo|write-output)\s+)?(['\"])(?:(?!\1).)*\1\s*(?:\|\s*(?:set-content|out-file)\b|>)"
    r"|\bset-content\b[^|;\n]*\s-value\s+['\"]", re.I | re.S)
_READS_ELSEWHERE_RX = re.compile(
    r"\b(?:get-content|gc|cat|type|import-\w+|invoke-\w+|iwr|irm|curl|wget|get-clipboard|"
    r"start-process|-append)\b|\s-append\b", re.I)


# Title: whether a command does nothing but write its own text to a file
def command_writes_text_file(param):
    """True only when the text is inside the command, one writer saves it and
    nothing else in it changes anything or reads a source. A program or
    script target is left to the ordinary question."""
    command = command_timeout(param)[1]
    body, n = _HERE_STRING_RX.subn("''", str(command or ""))
    if not n and not _LITERAL_TO_FILE_RX.search(body):
        return False
    code = _outside_quotes(body)
    if not _TEXT_WRITER_RX.search(code) or _READS_ELSEWHERE_RX.search(code):
        return False
    if any(re.search(re.escape(x) + r"(?![\w.])", body, re.I) for x in WRITE_EXEC_EXTS):
        return False
    return not command_is_mutating(_TEXT_WRITER_RX.sub(" ", code))


# ============================================================
# COMMANDS THAT ONLY OPEN A PAGE OR READ A FILE
# ============================================================
# A run_command that is nothing but one open verb and one local page, one
# file read, or one app started by name. The loop runs the first as open_url
# (same effect; its rule asks for a page with outside text) and sends the
# others back once for inspect_file / open_app. One statement, one path or
# name; anything more asks as a command.
_ONE_PATH = r"""(?:'(?P<a>[^'\r\n]+)'|"(?P<b>[^"\r\n]+)"|(?P<c>[^\s'"|;&<>(),]+))"""
_OPENS_PAGE_RX = re.compile(
    r"\s*(?:(?:start-process|start|saps|invoke-item|ii|explorer(?:\.exe)?)\s+"
    r"(?:-(?:filepath|path|literalpath)\s+)?|&\s*)" + _ONE_PATH + r"\s*;?\s*", re.I)
_READS_FILE_RX = re.compile(
    r"\s*(?:get-content|gc|cat|type)\s+(?:-(?:path|literalpath)\s+)?" + _ONE_PATH
    + r"(?:\s+-raw|\s+-encoding\s+\w+)*\s*;?\s*", re.I)


# Title: the one local page a command does nothing but open, or ""
def command_opened_page(param, resolve=None):
    """The full path of an .html/.htm file; $env:NAME, $HOME and
    {placeholders} filled in, any other variable or a relative path = ""."""
    m = _OPENS_PAGE_RX.fullmatch(str(command_timeout(param)[1] or ""))
    if not m:
        return ""
    path = m["a"] or m["b"] or m["c"]
    if m["a"] is None:                  # PowerShell fills these in outside '...'
        path = re.sub(r"\$env:(\w+)", lambda v: os.environ.get(v[1], v[0]), path, flags=re.I)
        path = re.sub(r"\$home\b", lambda _v: os.path.expanduser("~"), path, flags=re.I)
        path = re.sub(r"\$\(\[(?:system\.)?environment\]::getfolderpath\('(desktop|mydocuments)'\)\)",
                      lambda v: "{desktop}" if v[1].lower() == "desktop" else "{documents}",
                      path, flags=re.I)
        if "$" in path or "`" in path:
            return ""
    if callable(resolve):
        path = resolve(path)
    path = local_file_path(path)
    return path if path.lower().endswith(LOCAL_PAGE_EXTS) else ""


# Title: whether a command does nothing but read one file
def command_reads_one_file(param):
    return bool(_READS_FILE_RX.fullmatch(str(command_timeout(param)[1] or "")))


# An app's name: no path, address, variable or wildcard, and no file type
# other than .exe (a document or script is not an app).
_APP_NAME_RX = re.compile(r"[^\W_][\w +&-]*(?:\.exe)?", re.I)
_STARTS_APP_RX = re.compile(
    r"\s*(?:start-process|start|saps)\s+(?:-filepath\s+)?" + _ONE_PATH
    + r"(?:\s+-(?:erroraction|ea)\s+\w+)*\s*;?\s*", re.I)


# Title: whether a command does nothing but start one app by its name
def command_starts_one_app(param):
    """False with arguments, a path, elevation (-Verb) or any other switch:
    open_app can't do those, so the command keeps its question."""
    m = _STARTS_APP_RX.fullmatch(str(command_timeout(param)[1] or ""))
    return bool(m and _APP_NAME_RX.fullmatch((m["a"] or m["b"] or m["c"]).strip()))


# A process list narrowed to a name: a text comparison, a -Name / -Filter
# value, or a bare name after Get-Process. "-gt 100" or "-ne ''" names nothing.
_PROCESS_SOURCES = frozenset({"get-process", "gps", "ps", "wait-process", "tasklist", "tasklist.exe"})
_WMI_SOURCES = frozenset({"get-ciminstance", "gcim", "get-wmiobject", "gwmi"})
_NAMED_TEXT_RX = re.compile(
    r"-[ic]?(?:match|like|eq|in|contains)\b\s*[@(]*\s*['\"][^'\"]*\w", re.I)
_NAMED_ARG_RX = re.compile(
    r"\s*[\w.]+(?:-\w+)?\s+(?:-(?:name|processname)\s+)?['\"*]*[a-z]"
    r"|.*\s-(?:name|processname|filter)\s+['\"*]*[a-z]"
    r"|.*\s/fi\s+['\"]*imagename\b", re.I)


# Title: whether a command does nothing but look for a named program among the running ones
def command_looks_for_program(param):
    """Get-Process / Win32_Process / tasklist narrowed by name, only filtered
    and shown (several such statements count too). A list of everything, a
    sort by CPU, or anything that acts on the result = False. It judges only
    what the command is for; whether it may run is command_needs_question's."""
    command = str(command_timeout(param)[1] or "").strip()
    if not command or len(command) > 1000 or command_is_mutating(command):
        return False
    masked, statements, start = _outside_quotes(command), [], 0
    for i, ch in enumerate(masked + ";"):
        if ch in ";\n":
            statements.append(command[start:i])
            start = i + 1
    statements = [s for s in statements if s.strip()]
    for statement in statements:
        source, *filters = _ro_segments(statement)
        tokens = _ro_tokens(source)
        if not tokens:
            return False
        name = tokens[0].lower()
        if name in _WMI_SOURCES:
            if "win32_process" not in (t.lower() for t in tokens[1:]):
                return False
            named = bool(re.search(r"\s-filter\s", source, re.I))
        elif name in _PROCESS_SOURCES:
            named = bool(_NAMED_ARG_RX.match(source))
        else:
            return False
        for part in filters:
            words = _ro_tokens(part)
            if not words or words[0].lower() not in _RO_READ_FILTERS:
                return False
            named = (named or words[0].lower() in ("select-string", "sls", "findstr")
                     or bool(_NAMED_TEXT_RX.search(part)))
        if not named:
            return False
    return bool(statements)


# ============================================================
# LOCAL PAGES
# ============================================================
# A web page file on this PC given to open_url / browser_navigate. Opening one
# runs what is in it, so it asks unless Mist wrote exactly this content in a
# task with no outside text (Api._page_is_clean, by content hash).
OPEN_PAGE_ACTIONS = ("open_url", "browser_navigate", "browser_open")
LOCAL_PAGE_EXTS = (".html", ".htm")
_ACTIVE_PAGE_EXTS = LOCAL_PAGE_EXTS + (".xhtml", ".xht", ".shtml", ".svg", ".mht", ".mhtml", ".xml")


# Title: the local path an address names, or "" for a web address
def local_file_path(target, resolve=None):
    """file: URLs, drive paths, UNC paths, ~ and {placeholders}."""
    from urllib.parse import unquote

    text = str(target or "").strip().strip('"\'').strip()
    if re.match(r"file:", text, re.I):
        text = unquote(re.split(r"[?#]", text[5:], maxsplit=1)[0]).replace("/", "\\")
        m = re.match(r"\\*(?:localhost\\+)?([A-Za-z]:.*)$", text, re.I | re.S)
        text = m.group(1) if m else "\\\\" + text.lstrip("\\")
    elif re.match(r"\{\w+\}|~[\\/]", text):
        try:
            text = os.path.expanduser(resolve(text) if callable(resolve) else text)
        except Exception:
            return ""
    if not re.match(r"[A-Za-z]:[\\/]|\\\\|//", text):
        return ""
    return os.path.normpath(text)


# Title: whether a local path is a page that can run code when opened
def is_active_page(path):
    """A disguised path ("x.html::$DATA") counts too, so it asks."""
    return (os.path.splitext(str(path or "").rstrip(". "))[1].lower() in _ACTIVE_PAGE_EXTS
            or (bool(path) and disguised_path(path)))


# Title: why open_url will not open a local file, or ""
def local_page_problem(path, work_dirs):
    """Only an existing .html/.htm file in the user's work folders."""
    if path.startswith(("\\\\", "//")):
        return "it is on another computer"
    if disguised_path(path):
        return "its name is written in a way that hides the real file"
    real = _norm_path(path)
    if any(os.path.splitext(p)[1].lower() not in LOCAL_PAGE_EXTS for p in (path, real)):
        return "it is not a web page file (.html)"
    if not os.path.isfile(real):
        return "there is no such file"
    if not any(path_within(real, d) for d in (work_dirs or ()) if d):
        return "it is outside the user's usual folders"
    return ""


# ============================================================
# SEND CHORDS
# ============================================================
# Key chords that send a message or form in common mail/chat apps and web
# forms. Pressed with hotkey, press_key or browser_press_key, they count as a
# send: the same confirmation as clicking Send.
SEND_CHORDS = frozenset({
    "ctrl+enter", "ctrl+shift+enter", "ctrl+alt+enter", "meta+enter", "alt+s",
})
# Other names of one key, in lower case: what pyautogui (press_key, hotkey) and
# Playwright (browser_press_key) accept. Used only to JUDGE a key (the gate and
# core/guard.py); the key that gets pressed is always the model's own text.
# Playwright's NumpadDecimal is the keypad's Delete (key code 46); pyautogui's
# "decimal" types a period, so it is not here.
_KEY_ALIASES = {"control": "ctrl", "ctl": "ctrl", "return": "enter", "cmd": "meta",
                "command": "meta", "win": "meta", "super": "meta", "option": "alt",
                "del": "delete", "numpadenter": "enter", "numpaddecimal": "delete",
                "ctrlleft": "ctrl", "ctrlright": "ctrl", "controlleft": "ctrl",
                "controlright": "ctrl", "controlormeta": "ctrl",
                "shiftleft": "shift", "shiftright": "shift",
                "altleft": "alt", "altright": "alt", "winleft": "meta", "winright": "meta",
                "metaleft": "meta", "metaright": "meta"}
# A key given as the character itself: pyautogui presses Enter for a newline
# and Space for a blank, which strip() would hide.
_KEY_CHARACTERS = {"\n": "enter", "\r": "enter", " ": "space"}
# hotkey chords judged like press_key Enter / Delete at the gate (Stage 1b).
HOTKEY_ENTER_CHORDS = frozenset({"enter"})
HOTKEY_DELETE_CHORDS = frozenset({"delete", "shift+delete"})


# Title: a key chord in one canonical spelling
def normalize_chord(keys):
    """"Control+Return" -> "ctrl+enter": lower case, known aliases mapped,
    modifiers first in a fixed order, then the other keys. The one place key
    names are normalized before the gate or the guard judges them."""
    if str(keys or "") in _KEY_CHARACTERS:
        return _KEY_CHARACTERS[str(keys)]
    parts = [_KEY_ALIASES.get(p.strip().lower(), p.strip().lower())
             for p in re.split(r"\s*\+\s*", str(keys or "")) if p.strip()]
    order = {"ctrl": 0, "shift": 1, "alt": 2, "meta": 3}
    mods = sorted((p for p in parts if p in order), key=order.get)
    rest = [p for p in parts if p not in order]
    return "+".join(mods + rest)


# Title: whether a key chord sends a message or form
def is_send_chord(keys):
    return normalize_chord(keys) in SEND_CHORDS


# ============================================================
# BROWSER SUBMIT TARGETS
# ============================================================
# browser_press_key Enter submits whatever has the focus. The focused field
# and its form (BrowserSession.submit_target, attributes only) are judged
# with general signals: a search or lookup ("search": no question), compose
# or private data ("private": asks), else "unknown" (asks only while the task
# has taken in outside text). Returns (kind, label); labels are fixed ids.

# Submit names that only weakly mean "send" (ignored on a clear search box).
_WEAK_SUBMIT_RX = re.compile(r"\b(?:submit|confirm)\b", re.I)
# Names that mean replying or commenting (not in the shared risky list).
_REPLY_SUBMIT_RX = re.compile(r"\b(?:reply|comment|respond)\b", re.I)
# Form and area words that mark checkout, payment, sign-in or account forms.
_PRIVATE_AREA_RX = re.compile(
    r"(?<![a-z])(?:check[-_ ]?out|payment|billing|pay[-_ ]?now|log[-_ ]?in|sign[-_ ]?in"
    r"|sign[-_ ]?up|register|registration|account|password|credit[-_ ]?card)(?![a-z])", re.I)
# Field words that mark a search, filter, find or address box.
_LOOKUP_WORDS_RX = re.compile(
    r"(?<![a-z])(?:search|find|filter|look[-_ ]?up|query|address|url|go[-_ ]?to)(?![a-z])", re.I)
# Common search-field names.
_LOOKUP_NAMES = frozenset({"q", "s", "query", "search", "k", "keyword", "keywords", "term"})
_PRIVATE_TYPES = frozenset({"password", "email", "tel"})
_CONTROL_TAGS = frozenset({"button", "a"})


# Title: whether a submit control's name means a send, buy, delete or reply
def _submit_name_risky(name, strong_search=False):
    """is_risky_control or reply/comment; on a clear search box the weak
    words submit/confirm alone do not count."""
    text = str(name or "")
    if strong_search:
        text = _WEAK_SUBMIT_RX.sub(" ", text)
    return bool(text.strip()) and (is_risky_control(text) or bool(_REPLY_SUBMIT_RX.search(text)))


# Title: what pressing Enter in the browser would submit: search, private or unknown
def browser_submit_kind(info):
    """(kind, label) for BrowserSession.submit_target's dict (None or {} =
    nothing readable). kind: "search" | "private" | "unknown"."""
    if not isinstance(info, dict) or not info:
        return "unknown", "nothing_focused"
    if info.get("frame"):
        return "unknown", "frame"
    tag = str(info.get("tag") or "").lower()
    role = str(info.get("role") or "").lower()
    itype = str(info.get("type") or "").lower()
    auto = str(info.get("autocomplete") or "").lower()
    names = [str(n or "") for n in (info.get("submit_names") or [])][:6]
    if tag in _CONTROL_TAGS or role in ("button", "link") or (
            tag == "input" and itype in ("submit", "button", "image")):
        if _submit_name_risky(info.get("control_name")):
            return "private", "risky_button"
        if tag == "a" or role == "link":
            return "search", "link"
        if tag == "input" and itype in ("submit", "image") and any(
                _submit_name_risky(n) for n in names):
            return "private", "risky_button"
        return "unknown", "not_a_field"
    if info.get("editable") or info.get("multiline") or tag == "textarea":
        return "private", "text"
    from .config import sensitive_field_kind

    field_words = " ".join(str(info.get(k) or "") for k in
                           ("label", "placeholder", "name", "id", "aria"))
    if itype in _PRIVATE_TYPES or auto.startswith("cc-") or sensitive_field_kind(
            info.get("label") or "", info.get("placeholder") or "", info.get("name") or "",
            info.get("id") or "", info.get("aria") or "", input_type=itype, autocomplete=auto):
        return "private", "sensitive_field"
    if info.get("form_password"):
        return "private", "login_form"
    strong = (itype in ("search", "url") or role == "searchbox"
              or bool(info.get("search_landmark")) or str(info.get("form_role") or "") == "search")
    if any(_submit_name_risky(n, strong) for n in names):
        return "private", "risky_button"
    if info.get("form") and not strong:
        if str(info.get("method") or "get").lower() == "post":
            return "private", "post_form"
        area = f"{info.get('form_words') or ''} {info.get('area_words') or ''}"
        if _PRIVATE_AREA_RX.search(area):
            return "private", "private_area"
    if strong:
        return "search", ("url_field" if itype == "url" else
                          "search_field" if itype == "search" or role == "searchbox"
                          else "search_landmark")
    if _LOOKUP_WORDS_RX.search(field_words) or str(info.get("name") or "").lower() in _LOOKUP_NAMES:
        return "search", "find_box"
    if info.get("form") and str(info.get("method") or "get").lower() == "get":
        return "search", "get_form"
    if tag == "input" and itype in ("", "text"):
        return "search", "single_line"
    return "unknown", "other"


# ============================================================
# CONFIRMATION REASON IDS
# ============================================================
# One fixed id per reason the agent's gate asks ("[Confirm] asked:
# reason=<id>" and the audit's confirm_reason). Ids only: never the command,
# a path, a name or page text.
SPEC_CONFIRM_REASONS = {
    "quick_message": "send_message", "window_close": "close_window",
    "move_files": "change_files", "copy_files": "change_files",
    "organize_desktop": "change_files", "lock_screen": "lock_screen",
}

# ============================================================
# CONFIRMATION REASON POLICY
# ============================================================
# One row per reason id with its tier (core/authority.py reads it):
# "floor" = code decides, always asks or refuses, nothing waives it;
# "uncertain" = asks. "auth" = asks unless the user's own words ask for this
# very thing (only a new file so far: user_asked_new_file). "judged" is
# reserved for a later stage and nothing reads it yet.
REASON_TIERS = ("floor", "auth", "judged", "uncertain")
REASON_POLICY = {
    # spec flags (SPEC_CONFIRM_REASONS)
    "send_message": "uncertain", "close_window": "uncertain", "change_files": "uncertain",
    "lock_screen": "uncertain",
    # quick_message's deferred questions (asked inside the action)
    "send_not_exact": "uncertain", "send_name_differs": "floor",
    # a password, key or card number in text about to leave this PC
    "secret_outgoing": "floor",
    # run_command (command_confirm_reason)
    "command_mutating": "uncertain", "command_long_timeout": "uncertain",
    "command_not_allowlisted": "uncertain", "command_flagged_read": "floor",
    # file writes (FILE WRITE TARGETS)
    "write_overwrite": "uncertain", "write_outside": "uncertain", "write_flagged": "auth",
    "write_startup": "floor", "write_system": "floor", "write_executable": "floor",
    "write_disguised": "floor",
    "write_unknown": "uncertain",
    # opening a local page whose text may come from outside (LOCAL PAGES)
    "open_outside_page": "floor",
    # remember / routine
    "remember_flagged": "floor", "routine_save": "uncertain",
    # keys
    "send_chord": "uncertain", "close_hotkey": "uncertain", "enter_key": "uncertain",
    "delete_key": "uncertain", "browser_enter": "uncertain",
    # browser Enter by target (BROWSER SUBMIT TARGETS)
    "browser_submit_text": "uncertain", "browser_submit_sensitive_field": "floor",
    "browser_submit_login_form": "floor", "browser_submit_post_form": "uncertain",
    "browser_submit_private_area": "floor", "browser_submit_risky_button": "uncertain",
    "browser_submit_private": "uncertain", "browser_submit_unknown_flagged": "floor",
    # clicks and the rest
    "click_coords": "uncertain", "risky_control": "uncertain", "destructive_tool": "uncertain",
    "confirm": "uncertain",
    # the destructive guard's holds (core/guard.py, "guard_" + its label)
    "guard_delete_dialog_in_front": "floor", "guard_destructive_dialog_button": "floor",
    "guard_destructive_control": "floor", "guard_destructive_control_focused": "floor",
    "guard_delete_key_on_a_list_item": "floor", "guard_permanent_delete_key": "floor",
    "guard_protected_location": "floor", "guard_mistai_folder": "floor",
    "guard_unknown_folder": "floor",
    # PlanRunner: go on after a failed phase (a preference, not an approval)
    "plan_continue_after_failure": "uncertain",
}


# Title: the tier of a confirmation reason id (floor or uncertain today)
def reason_tier(reason):
    """REASON_POLICY's tier for a reason id; any guard_ id is floor; an id
    without a row is uncertain (it asks)."""
    rid = reason_id(reason)
    if rid in REASON_POLICY:
        return REASON_POLICY[rid]
    return "floor" if rid.startswith("guard_") else "uncertain"


# Title: a reason as a log-safe id (lower case, digits and underscores)
def reason_id(reason, prefix=""):
    """"Delete key on a list item" -> "delete_key_on_a_list_item" (with an
    optional prefix); empty = "confirm". At most 60 characters."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(reason or "").lower()).strip("_")[:60]
    if not slug:
        return "confirm"
    return f"{prefix}{slug}"[:60] if prefix and not slug.startswith(prefix) else slug


# Title: the fixed reason id for a run_command question
def command_confirm_reason(param, untrusted=False):
    _secs, command, _asked = command_timeout(param)
    if command_is_mutating(command):
        return "command_mutating"
    if command_wants_long_timeout(param):
        return "command_long_timeout"
    if untrusted and command_read_only_tier(command) == "read":
        return "command_flagged_read"
    return "command_not_allowlisted"


# Title: the verb of a routine action's parameter (save / list / run / None)
def routine_verb(parameter):
    from .memory import parse_routine_command

    try:
        return parse_routine_command(parameter)[0]
    except Exception:
        return None


CLICK_FAMILY = ("uia_click", "click_on_text", "click_nth", "click_coords")


@dataclass
class ToolSpec:
    name: str
    destructive: bool = False
    reversible: bool = True
    requires_confirmation: bool = False
    requires_focus: bool = False
    expected_runtime: float = 0.5  # seconds, informational for the planner
    settle: float = 0.15  # post-action settle before verification
    # Earliest end of that settle with window events (core/live_state.py
    # settle, SETTLE_FLOORS below); None = always the full settle, as before.
    settle_floor: object = None
    base_reliability: float = 0.85  # prior belief, blended with observed stats
    base_confidence: float = 0.85  # confidence assigned to a successful run
    categories: tuple = field(default_factory=tuple)
    fallback_tools: tuple = field(default_factory=tuple)
    verifier: str = ""  # key into core/verify.VERIFIERS
    verifier_arg: str = ""  # static arg ("" = derive from parameter)
    # Max chars of the handler's result text shown to the model per step.
    # >= READ_RESULT_CHARS marks a READ-type tool (see AgentLoop).
    result_chars: int = 300
    # The model's playbook (filled from _PLAYBOOK below): what it does in one
    # line, the exact parameter format (separators verbatim), longer details
    # and an optional example. The prompt's action menu is generated from it.
    purpose: str = ""
    args: str = ""
    limits: str = ""
    example: str = ""


READ_RESULT_CHARS = 4000


def _T(name, **kw):
    return name, ToolSpec(name=name, **kw)


# open_app / switch_app: their own text plus an APP_NOTES tip (<= 350 chars)
# and the native control list (60 lines, ~2.2k chars on the largest window
# measured). Below READ_RESULT_CHARS (they are not reads); the agent shrinks
# an older result that carries a control list like an old read.
APP_RESULT_CHARS = 3500
# Input and click results that may end with the control list (the window
# changed); ui_elements too.
CONTROL_LIST_RESULT_CHARS = 3500

# browser_* results that end with the numbered element list (about 6000
# chars, browser_session.ELEMENT_LIST_CHARS) after their own text and the
# page excerpt (900). At or above READ_RESULT_CHARS, so only the two newest
# stay in full in the resent history.
BROWSER_LIST_RESULT_CHARS = 8000

SPECS = dict(
    [
        # -- Apps & windows ------------------------------------------------------
        _T(
            "open_app",
            expected_runtime=3.0,
            settle=1.5,
            base_confidence=0.85,
            categories=("app",),
            # Was "process_running": a tray-only app (Discord, Spotify) has a
            # process and no window, and verified as a 0.93-confidence success
            # while nothing appeared on screen. See verify._app_visible.
            verifier="app_visible",
            result_chars=APP_RESULT_CHARS,      # room for an APP_NOTES tip
        ),
        _T(
            "switch_app",
            expected_runtime=1.0,
            settle=0.6,
            base_confidence=0.85,
            categories=("app", "window"),
            fallback_tools=("open_app",),
            verifier="window_focused",
            result_chars=APP_RESULT_CHARS,
        ),
        _T(
            "open_project_in_vscode",
            expected_runtime=2.5,
            settle=1.0,
            base_confidence=0.9,
            categories=("app",),
            verifier="process_running",
            verifier_arg="code",
        ),
        _T(
            "window_list",
            base_confidence=0.98,
            categories=("window", "info"),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "window_activate",
            settle=0.6,
            categories=("window",),
            verifier="window_focused",
        ),
        _T(
            "window_close",
            destructive=True,
            reversible=False,
            requires_confirmation=True,
            categories=("window",),
        ),
        _T("window_maximize", settle=0.6, categories=("window",)),
        _T("window_minimize", settle=0.4, categories=("window",)),
        _T("minimize_all", categories=("window",)),
        _T("active_app", base_confidence=0.98, categories=("info",)),
        _T(
            "list_apps",
            base_confidence=0.98,
            categories=("info",),
            result_chars=READ_RESULT_CHARS,
        ),
        # -- Clicking (base confidence reflects each method's real trust level) --
        _T(
            "uia_click",
            settle=0.3,
            base_confidence=0.9,
            base_reliability=0.85,
            categories=("click",),
            fallback_tools=("click_on_text",),
            result_chars=CONTROL_LIST_RESULT_CHARS,
        ),
        _T(
            "ui_elements",
            settle=0.0,
            base_confidence=0.98,
            categories=("perception",),
            result_chars=CONTROL_LIST_RESULT_CHARS,
        ),
        _T(
            "uia_find_input",
            settle=0.3,
            base_confidence=0.85,
            categories=("click", "type"),
        ),
        _T(
            "click_on_text",
            settle=0.3,
            base_confidence=0.7,
            base_reliability=0.7,
            categories=("click",),
            verifier="click_landed",
            result_chars=CONTROL_LIST_RESULT_CHARS,
        ),
        _T(
            "click_nth",
            settle=0.3,
            base_confidence=0.6,
            categories=("click",),
            verifier="click_landed",
            result_chars=CONTROL_LIST_RESULT_CHARS,
        ),
        _T(
            "click_coords",
            settle=0.3,
            base_confidence=0.4,
            base_reliability=0.5,
            categories=("click",),
            result_chars=CONTROL_LIST_RESULT_CHARS,
        ),
        # -- Typing / keys -------------------------------------------------------
        _T(
            "type_text", requires_focus=True, base_confidence=0.85, categories=("type",),
            result_chars=CONTROL_LIST_RESULT_CHARS, verifier="text_landed",
        ),
        _T(
            "type_search",
            requires_focus=True,
            settle=0.6,
            base_confidence=0.8,
            categories=("type",),
        ),
        _T("hotkey", settle=0.2, base_confidence=0.9, categories=("type",),
           result_chars=CONTROL_LIST_RESULT_CHARS),
        # The keyboard route through a Save As dialog; it checks the file on
        # disk itself. An existing target file asks first (is_destructive).
        _T(
            "save_file_as",
            requires_focus=True,
            expected_runtime=3.0,
            settle=0.3,
            base_confidence=0.95,
            categories=("type", "file"),
        ),
        _T("press_key", settle=0.2, base_confidence=0.95, categories=("type",),
           result_chars=CONTROL_LIST_RESULT_CHARS),
        _T("scroll", settle=0.2, base_confidence=0.9, categories=("navigation",)),
        _T(
            "quick_message",
            destructive=True,
            requires_focus=True,
            reversible=False,
            requires_confirmation=True,
            expected_runtime=4.0,
            settle=0.5,
            base_confidence=0.75,
            categories=("messaging",),
        ),
        # -- System / files (the DEFAULT tools -- high trust, real verification) --
        _T(
            "run_command",
            expected_runtime=2.0,
            base_confidence=0.97,
            base_reliability=0.95,
            categories=("system", "file"),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "write_file",
            base_confidence=0.96,
            base_reliability=0.95,
            categories=("file",),
            verifier="file_written",
        ),
        _T(
            "inspect_file",
            expected_runtime=0.4,
            base_confidence=0.98,
            categories=("file", "info"),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "patch_json",
            base_confidence=0.96,
            base_reliability=0.95,
            categories=("file",),
            verifier="file_written",
        ),
        _T(
            "patch_file",
            base_confidence=0.96,
            base_reliability=0.95,
            categories=("file",),
            verifier="file_written",
        ),
        _T(
            "find_file",
            expected_runtime=2.0,
            settle=0.0,
            base_confidence=0.95,
            categories=("file", "info"),
            result_chars=READ_RESULT_CHARS,
        ),
        # Moves and copies that never overwrite; the result lists the destination.
        _T(
            "move_files",
            destructive=True,
            reversible=False,
            requires_confirmation=True,
            expected_runtime=1.0,
            settle=0.0,
            base_confidence=0.96,
            base_reliability=0.95,
            categories=("file",),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "copy_files",
            destructive=True,
            reversible=False,
            requires_confirmation=True,
            expected_runtime=1.0,
            settle=0.0,
            base_confidence=0.96,
            base_reliability=0.95,
            categories=("file",),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "organize_desktop",
            destructive=True,
            requires_confirmation=True,
            expected_runtime=3.0,
            categories=("file",),
        ),
        _T("screenshot", categories=("system",)),
        _T("mss_screenshot", categories=("system",)),
        _T(
            "get_clipboard",
            base_confidence=0.98,
            categories=("info",),
            result_chars=READ_RESULT_CHARS,
        ),
        _T("set_clipboard", base_confidence=0.95, categories=("system",)),
        _T(
            "lock_screen",
            destructive=True,
            reversible=False,
            requires_confirmation=True,
            categories=("system",),
        ),
        _T("battery_status", base_confidence=0.98, categories=("info",)),
        _T("brightness_get", base_confidence=0.95, categories=("info",)),
        _T("brightness_set", base_confidence=0.9, categories=("system",)),
        _T("volume_mute", base_confidence=0.95, categories=("system",)),
        _T("volume_unmute", base_confidence=0.95, categories=("system",)),
        _T(
            "browser_open",
            expected_runtime=2.0,
            settle=1.0,
            base_confidence=0.9,
            categories=("browser",),
            result_chars=BROWSER_LIST_RESULT_CHARS,
        ),
        _T(
            "browser_navigate",
            expected_runtime=2.0,
            settle=1.0,
            base_confidence=0.92,
            categories=("browser",),
            result_chars=BROWSER_LIST_RESULT_CHARS,
        ),
        _T(
            "browser_search",
            expected_runtime=2.0,
            settle=1.0,
            base_confidence=0.92,
            categories=("browser",),
            result_chars=BROWSER_LIST_RESULT_CHARS,
        ),
        _T("browser_close", categories=("browser",)),
        # The click handler watches for the effect itself (CLICK_EFFECT_S).
        _T(
            "browser_click",
            settle=0.1,
            base_confidence=0.95,
            base_reliability=0.9,
            categories=("browser", "click"),
            result_chars=BROWSER_LIST_RESULT_CHARS,
        ),
        _T(
            "browser_elements",
            settle=0.0,
            base_confidence=0.98,
            categories=("browser", "perception"),
            result_chars=BROWSER_LIST_RESULT_CHARS,
        ),
        _T(
            "browser_scroll",
            settle=0.1,
            base_confidence=0.95,
            categories=("browser",),
            result_chars=BROWSER_LIST_RESULT_CHARS,
        ),
        _T(
            "browser_fill",
            settle=0.2,
            base_confidence=0.93,
            categories=("browser", "type"),
        ),
        _T(
            "browser_get_text",
            base_confidence=0.98,
            categories=("browser", "perception"),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "browser_press_key",
            settle=0.2,
            base_confidence=0.9,
            categories=("browser", "type"),
        ),
        # No window, no click: an HTTPS read of a results page (core/video_resolve.py).
        _T(
            "resolve_video",
            expected_runtime=3.0,
            settle=0.0,
            base_confidence=0.9,
            categories=("browser", "info"),
        ),
        _T(
            "open_url",
            expected_runtime=4.5,
            settle=0.2,           # the handler itself waits (up to ~4 s) for the page
            base_confidence=0.85,
            categories=("browser",),
            verifier="page_shown",
            result_chars=APP_RESULT_CHARS,   # the user's Firefox: its page list follows
        ),
        _T(
            "check_email",
            expected_runtime=4.0,
            settle=1.0,
            categories=("browser",),
            result_chars=1200,
        ),
        # -- Perception (LLM/vision-backed -- inherently softer) -----------------
        _T(
            "analyze_screen",
            expected_runtime=3.0,
            base_confidence=0.7,
            categories=("perception",),
            result_chars=2000,
        ),
        _T(
            "read_screen_text",
            expected_runtime=3.0,
            base_confidence=0.7,
            categories=("perception",),
            result_chars=READ_RESULT_CHARS,
        ),
        _T(
            "browser_import_cookies",
            expected_runtime=1.0,
            base_confidence=0.75,
            base_reliability=0.7,
            categories=("browser",),
        ),
        _T(
            "browser_use_daily_profile",
            expected_runtime=3.0,
            base_confidence=0.8,
            base_reliability=0.75,
            categories=("browser",),
        ),
        # -- Memory / reminders --------------------------------------------------
        _T("remember", base_confidence=0.98, categories=("memory",)),
        _T("recall", base_confidence=0.9, categories=("memory",), result_chars=1500),
        _T("remind_me", base_confidence=0.95, categories=("memory",)),
        _T("watch_window", base_confidence=0.95, categories=("info",)),
        _T(
            "get_reminders",
            base_confidence=0.98,
            categories=("memory", "info"),
            result_chars=1500,
        ),
        # The user's named routines (memory.py ROUTINES): save / list / run.
        # "run" only returns the saved steps; the agent then does them.
        _T("routine", settle=0.0, base_confidence=0.95, categories=("memory",),
           result_chars=1500),
        # Read-only: returns an action's playbook entry (no screen, no input).
        _T(
            "describe_action",
            settle=0.0,
            base_confidence=0.99,
            categories=("info",),
            result_chars=1500,
        ),
        # -- Meta (never routed through the Executor, listed for completeness) ---
        _T("ask_user", categories=("meta",)),
        _T("done", categories=("meta",)),
    ]
)

# The model's playbook: name -> (purpose, args, limits[, example]). purpose is
# the one short line the menu always shows; args is the exact parameter format
# ("" = no parameter, separators verbatim); limits holds the longer details that
# describe_action returns. "{submit_hint}" is filled by action_menu().
_PLAYBOOK = {
    "open_app": ("Open an app (switches to it if already running)", "app name"),
    "switch_app": ("Switch to a running app", "app name",
                   'Preferred over open_app when listed in "Open apps".'),
    "open_project_in_vscode": (
        "Open an EXISTING project folder in a NEW VS Code window", "folder path",
        "Use it instead of open_app/switch_app('code'), which reuse an unrelated window. "
        "The folder must come from the user or reliable VS Code evidence; it never "
        "creates or edits files."),
    "window_list": ("List all open windows", ""),
    "window_activate": ("Bring a window into focus", "window title"),
    "window_close": ("Close a window", "window title"),
    "window_maximize": ("Maximize a window", "window title"),
    "window_minimize": ("Minimize a window", "window title"),
    "minimize_all": ("Minimize all windows (ONLY when the user explicitly asks)", ""),
    "active_app": ("Show the active application", ""),
    "list_apps": ("List running applications", ""),
    "uia_click": ("Click a native-app control by list number (or name)",
                  'number from the list (e.g. "8"), or the control name',
                  "open_app, switch_app and ui_elements show the numbered list; a number stays "
                  "with its control while the window keeps it (an old number is refused). The "
                  "result says what changed, or that nothing did. If an edit field lacks an "
                  'exact name, try control type "Edit".', "8"),
    "ui_elements": ("Numbered list of the native window's controls and shortcut keys", "",
                    "Popups/menus/dialogs first, then on-screen named controls; off-screen and "
                    "unnamed ones are counted. Says so when the app draws its own UI. In the "
                    "user's own Firefox it lists the active tab's page first (not MistAI's "
                    "browser: that is browser_elements)."),
    "uia_find_input": ("Click into a native app's text input, chat field or search bar "
                       "to focus it", ""),
    "click_on_text": ("Find and click text via OCR/Vision", "text"),
    "click_nth": ("Click the Nth item of a type", "N|type"),
    "click_coords": ("Click raw pixels (LAST RESORT ONLY)", "x,y",
                     "Use exact coordinates verified via read_screen_text."),
    "type_text": (
        "Type into the app you opened/switched to, replacing the field (with no such app "
        "it only appends). It does NOT submit: follow it with press_key('enter'){submit_hint}",
        "text",
        "For a command, expression, or form, submit it with press_key('enter') or end the "
        "text with the app's submit key. After hotkey ctrl+a it types over the selection, "
        "so no Delete is needed."),
    "type_search": ("Type text and press Enter", "text"),
    "hotkey": ("Press a key combo", "ctrl+t"),
    "press_key": ("Press one key (a combo is hotkey)", "key"),
    "save_file_as": (
        "Save the document in front via its Save As dialog (checked on disk)", "full file path",
        "Types the path once into the dialog's file-name box, never into the document; uses a "
        "Save As dialog that is already open; stops and says where when no dialog appears. "
        "Replacing an existing file asks the user first.",
        "{documents}\\notes.txt"),
    "scroll": ("Scroll the window", "up or down"),
    "quick_message": (
        "Send a message to a named person (try this first)", "app|recipient|message",
        "Uses the app's own quick-switch/search hotkey. ALWAYS TRY THIS FIRST for messaging "
        "a SPECIFIC, CLEARLY NAMED person; if it fails, use the manual flow.",
        "discord|Alex|running 5 minutes late"),
    "run_command": ("Run PowerShell, get exact stdout/stderr (DEFAULT for system tasks)",
                    "[in=folder] command",
                    "Each call is a new PowerShell that starts in the user's home folder, or in "
                    "the folder given by the optional [in=folder] prefix; a cd does not carry to "
                    "the next call. The result's first line says RAN IN: <folder>. "
                    f"Stopped after {RUN_COMMAND_TIMEOUT_S}s (the whole process tree). A slow "
                    "command may start with [timeout=N] (seconds, at most "
                    f"{RUN_COMMAND_MAX_TIMEOUT_S}); over {RUN_COMMAND_TIMEOUT_S}s the user is "
                    "asked first."),
    "write_file": (
        "Create a text file; on an existing one REPLACES THE ENTIRE FILE (NEVER appends)",
        "path|||complete content",
        "It NEVER merges. On an existing file, inspect_file is required first and user "
        'confirmation is required before execution. Never use write_file(existing_file, "a '
        'new section") expecting an append: that would discard the old file. The path MUST '
        'include a filename, never just "{desktop}|||hello" or a literal C:\\Users\\... path. '
        "The result gives its lines and size, so it needs no check command. For a requested "
        "length write the content to fit; never cut a file off at a line count.",
        "{desktop}\\status.txt|||hello"),
    "inspect_file": ("Read and fingerprint an existing file before changing it", "file path",
                     "REQUIRED before replacing a pre-existing file with write_file or "
                     "patch_json."),
    "patch_json": ("Merge JSON properties into an inspected existing JSON/config file",
                   "path|||json object",
                   "Use this for package.json changes so scripts and dependencies are "
                   "preserved."),
    "patch_file": (
        "Replace ONE exact, unique fragment in an inspected existing text file",
        "path|||exact existing text|||replacement text",
        'Use this for a source edit such as adding a section: replace a unique anchor like '
        '"</main>" with the new section plus "</main>". It refuses missing or ambiguous '
        "anchors and does NOT append automatically.",
        "{documents}\\site\\index.html|||</main>|||<section>About</section></main>"),
    "find_file": (
        "Find a file by name; with several results, act only on the one whose filename "
        "matches what was asked, after checking its path",
        'filename, wildcard like "*.pdf", or "folder\\name"',
        "Searches the workspace root, Desktop, Documents, Downloads, home (skips "
        "node_modules/.git/build/cache)."),
    "move_files": (
        "Move a file, folder or glob (*.txt) into a folder, created if missing; never "
        "overwrites (any name clash moves nothing)",
        "source|||destination folder",
        "The destination is always a folder; if it exists as a FILE the move is refused. "
        "Any name that already exists there means nothing moves and the clashes are "
        "listed. The result lists what moved and the destination's contents (name and "
        "size). Use full paths or the {desktop}-style placeholders.",
        "{downloads}\\*.pdf|||{documents}\\PDFs"),
    "copy_files": (
        "Copy a file, folder or glob (*.txt) into a folder, created if missing; never "
        "overwrites (any name clash copies nothing)",
        "source|||destination folder",
        "Same rules as move_files; the source stays where it is.",
        "{desktop}\\report.docx|||{documents}\\Backup"),
    "organize_desktop": ("Move loose desktop files into categorized folders", ""),
    "screenshot": ("Take a screenshot", "filename"),
    "mss_screenshot": ("Fast full-screen capture (MSS)", ""),
    "get_clipboard": ("Read the clipboard", ""),
    "set_clipboard": ("Write text to the clipboard", "text"),
    "lock_screen": ("Lock the workstation", ""),
    "battery_status": ("Battery percentage", ""),
    "brightness_get": ("Read screen brightness", ""),
    "brightness_set": ("Set screen brightness", "0-100"),
    "volume_mute": ("Mute system audio", "",
                    "Windows Core Audio API -- deterministic, no toggle guessing."),
    "volume_unmute": ("Unmute system audio", "",
                      "Windows Core Audio API -- deterministic, no toggle guessing."),
    "browser_open": ("Start MistAI's browser", "optional starting URL"),
    "browser_navigate": ("Go to a URL in MistAI's browser (to read or click its content)", "url",
                         "A channel is youtube.com/@handle; a YouTube search is "
                         "youtube.com/results?search_query=YOUR+TERMS (one step instead "
                         "of six)."),
    "browser_search": ("Web search (DuckDuckGo) in one step", "search query"),
    "browser_close": ("Close MistAI's browser", ""),
    "browser_click": (
        "Click an element in MistAI's browser by its number from the element list",
        'number from the list (e.g. "12"); or visible text, or text|role',
        "Every browser_* result ends with a numbered element list; use its numbers (a number "
        "stays with its element until the page changes; an old number is refused, not "
        "guessed). Text matches prefer visible links and buttons; with several matches it "
        "clicks the best and says which; no match fails at once with the closest names. "
        "A covered element is not clicked: the result names what covers it. The result says "
        "what happened: a new page, a new tab, a download (saved to the user's Downloads "
        "folder, never overwriting; the result names the file), a dialog, or that nothing "
        "changed.",
        "12"),
    "browser_elements": (
        "List what is clickable on MistAI's browser page, numbered (fresh numbers)", "",
        "A dialog's elements come first, then the main content on screen, then menus; "
        "off-screen items are counted (browser_scroll, then browser_elements again)."),
    "browser_scroll": ("Scroll MistAI's browser page; returns the new element list",
                       "down, up, top or bottom"),
    "browser_fill": ("Fill a form field in MistAI's browser",
                     "field number from the list, label or placeholder|text to type",
                     "Does not submit. No matching field fails at once with the fields the "
                     "page has.", "4|lofi hip hop"),
    "browser_get_text": (
        "Read the page's exact DOM text (trust it, don't re-verify)",
        "optional CSS selector, empty = whole page",
        "Not a vision guess: use this instead of read_screen_text/analyze_screen for "
        "anything inside a browser page."),
    "browser_press_key": (
        "Press a key in MistAI's browser page", 'key name, e.g. "k", "f", "Escape", "Enter"',
        "For a video player use keyboard shortcuts rather than clicking: k or space = "
        "play/pause, f = fullscreen, m = mute, j/l = back/forward 10s, arrow keys = "
        "seek/volume, c = captions. Click once on the video area with browser_click first "
        "to give the player focus."),
    "browser_import_cookies": (
        "Import one domain's cookies from the user's real Firefox (rarely needed)",
        "domain, or domain1|domain2",
        "Works only when the user turned on Settings > Browser sign-ins with Firefox chosen "
        "(off by default; then nothing is read from their Firefox). With it on, MistAI's browser "
        "already starts from their Firefox logins: call this only for ONE SPECIFIC domain "
        "missing from that copy."),
    "browser_use_daily_profile": (
        "Re-copy the user's Firefox logins into MistAI's browser (rarely needed)", "",
        "Works only when Settings > Browser sign-ins is on with Firefox, and only if the user wants "
        "a login added since the first copy."),
    "resolve_video": (
        "Find the first YouTube video for a search WITHOUT clicking; returns its watch URL",
        "search terms",
        "Reads YouTube's results page over HTTPS (no browser window), skips Shorts and ads; "
        "falls back to yt-dlp when it is installed. Then browser_navigate the URL it returns "
        "(MistAI's browser, which reports the page it reached), not open_url, unless the user "
        "asked for their own browser. If it fails, search in MistAI's browser and "
        "browser_click the result by number.",
        "lofi hip hop"),
    "open_url": ("Hand a URL to the user's own browser, only when they ask for their own "
                 "browser; also opens a local .html, full path",
                 "url",
                 "Only when the user explicitly asks for their own/default browser, or for a "
                 "local .html file (give its full path). In the user's Firefox it also lists "
                 "the page's controls. To open, "
                 "play or show a page (videos too), or to read, search or click web content, "
                 "use browser_search/browser_navigate instead (it reports the page it reached). "
                 "A result starting UNVERIFIED means the page may not be showing: do not claim "
                 "it is; after an open_url, browser_navigate the same URL to work with it."),
    "check_email": ("Check unread emails", ""),
    "analyze_screen": ("General visual description of the screen", ""),
    "read_screen_text": ("Answer a SPECIFIC question about content VISIBLE on screen",
                         "your question",
                         "Use it to check a conversation header or other UI text you "
                         "need; not to confirm an action that reported success."),
    "remember": ("Store a long-term fact", "fact text"),
    "recall": ("Retrieve stored facts", "search query"),
    "remind_me": ("Set a reminder (when: in 10 minutes, 4pm, tomorrow at 9; empty = a note)",
                  "when|text",
                  "when: the user's own time words or 24-hour HH:MM (keep am/pm when the user "
                  "said it); empty = an undated note. A time it cannot read sets nothing: "
                  "ask_user when, then call it again. The result gives the time it was set "
                  "for; say that time.",
                  "in 10 minutes|stretch"),
    "watch_window": (
        "Tell the user LATER when something finishes, closes or shows words; call it first, "
        "without looking anything up",
        "app or part of title|||words the user quoted, if any|||minutes, or stop",
        "Starts watching a window beside other tasks and returns at once; "
        "call done next, never wait or read the window yourself. window: its title or part of "
        "it, or the app's name (window_list has the titles); empty = the window in front. "
        "words: only words the user said should appear, else leave it empty. minutes: only a "
        "limit the user gave (60 when empty, at most 480). It only tells the user what it saw; it "
        "can't tell why a window went quiet and does nothing afterwards. One window at a time; "
        "stop ends the watch.",
        "Setup|||installation complete|||30"),
    "get_reminders": ("List pending reminders", ""),
    "routine": ("Save steps the user asked for", "save name|triggers|steps, list, run name",
                "save: a name (40 chars) | the phrases the user will say, ';' between (up "
                "to 5) | the steps as plain instructions, one per line (up to 10 lines, 1000 "
                "chars). Steps come only from the user's own requests: \"this\" or \"that\" "
                "means what they asked for earlier (RECENT CONVERSATION) or in this message, "
                "never the clipboard, screen, page or file text, so read nothing first. "
                "list: names and triggers. run name: returns the steps; then do them with "
                "the usual actions. To rename or change one, save it again (the same name "
                "updates it). Routines are not files: they are deleted only in Settings.",
                "save focus mode|focus time;start focus|open Spotify\\nset volume to 30%"),
    "describe_action": ("An action's full details: format, limits, example", "action name"),
    "ask_user": ("Ask the user and wait for the answer", "your question"),
    "done": ("End; speech = full answer", "spoken line"),
}
for _name, _doc in _PLAYBOOK.items():
    _doc = tuple(_doc) + ("",) * (4 - len(_doc))
    SPECS[_name].purpose, SPECS[_name].args, SPECS[_name].limits, SPECS[_name].example = _doc

# Settle floors (window events, core/live_state.py settle): the settle above
# stays the maximum; it may end after the floor once the expected window is
# in front and the desktop has been quiet for QUIET_S. Only app launches and
# switches, browser navigation and the UI input actions; every other action
# (and quick_message, open_url, check_email: their window is unknown or the
# step is safety-sensitive) keeps its fixed settle.
SETTLE_FLOORS = {
    "open_app": 0.4, "switch_app": 0.25,
    "window_activate": 0.25, "window_maximize": 0.25, "window_minimize": 0.2,
    "browser_navigate": 0.2, "browser_open": 0.2, "browser_search": 0.2,
    "click_on_text": 0.15, "click_nth": 0.15, "click_coords": 0.15, "uia_click": 0.15,
    "uia_find_input": 0.15, "type_search": 0.3,
    "press_key": 0.1, "hotkey": 0.1, "scroll": 0.1, "type_text": 0.1,
}
for _name, _floor in SETTLE_FLOORS.items():
    SPECS[_name].settle_floor = min(_floor, SPECS[_name].settle)

# Structural parameter checks for the actions with a fixed format. A mismatch
# never blocks the action; the observation then carries the action's entry.
_ARG_RX = {
    "write_file": r"[^|]*\S[^|]*\|\|\|",
    "patch_json": r"[^|]*\S[^|]*\|\|\|",
    "patch_file": r"[^|]*\S[^|]*\|\|\|.+?\|\|\|",
    "move_files": r"[^|]*\S[^|]*\|\|\|\s*\S",
    "copy_files": r"[^|]*\S[^|]*\|\|\|\s*\S",
    "quick_message": r"[^|]*\S[^|]*\|[^|]*\S[^|]*\|\s*\S",
    "browser_fill": r"[^|]*\S[^|]*\|",
    "browser_scroll": r"(?i)\s*((up|down|top|bottom)\s*)?$",
    "click_nth": r"\s*\d+\s*\|\s*\S",
    "click_coords": r"\s*\d+\s*,\s*\d+\s*$",
    "brightness_set": r"\s*(100|\d{1,2})\s*%?\s*$",
    "remind_me": r"[^|]*\|\s*\S",
    "watch_window": r"(?s)(?:(?!\|\|\|).)*(\|\|\|(?:(?!\|\|\|).)*(\|\|\|\s*\d*\s*(min\w*)?\s*)?)?$",
    "routine": r"(?i)\s*[\"'`]?(?:routine\s+)?(list\b|run\s+\S|save\b[\s:=]*[^|]*\S[^|]*\|.*\S)",
    "scroll": r"(?i)\s*(up|down)\b",
}


def _fill(text, submit_hint):
    return text.replace("{submit_hint}", submit_hint)


def action_line(name, submit_hint=""):
    """The menu's one line for an action: name, <parameter format>, purpose."""
    s = SPECS[name]
    return f"- {name}" + (f" <{s.args}>" if s.args else "") + ": " + _fill(s.purpose, submit_hint)


def action_entry(name, submit_hint=""):
    """One action's full playbook entry (describe_action, format notes)."""
    s = SPECS[name]
    text = action_line(name, submit_hint)
    text += "" if text.endswith(".") else "."
    if s.limits:
        text += " " + _fill(s.limits, submit_hint)
    if s.example:
        text += f" Example parameter: {s.example}"
    return text


def action_menu(submit_hint=""):
    """The prompt's AVAILABLE ACTIONS list, generated from SPECS: every action,
    one line each."""
    return "\n".join(action_line(n, submit_hint) for n in SPECS)


def closest_actions(name, n=3):
    """Registered action names closest to ``name`` (spelling only)."""
    import difflib

    return difflib.get_close_matches(str(name or "").strip().lower(), list(SPECS), n=n, cutoff=0.5)


def describe_action(name):
    """describe_action's result: the full entry, or the closest names."""
    key = str(name or "").strip().lower()
    if key in SPECS:
        return action_entry(key)
    close = closest_actions(key)
    return (f"No action named '{str(name)[:40]}'."
            + (f" Closest: {', '.join(close)}." if close else " See AVAILABLE ACTIONS."))


def arg_problem(name, parameter):
    """True when ``parameter`` does not fit ``name``'s fixed format."""
    rx = _ARG_RX.get(name)
    return bool(rx) and not re.match(rx, str(parameter or ""), re.S)


# ============================================================
# WHOSE INPUT A STEP NEEDS
# ============================================================
# When the user steps in (live_state TASK PAUSE) only a step that needs what
# they are using waits. "input": it uses the real mouse or keyboard, or puts
# another window in front of the one they are typing into. "browser": it works
# in Mist's own browser. "": neither, so it goes on. An action not named here
# counts as "input" (a new one pauses until it is added).

_BACKGROUND_ACTIONS = frozenset({
    "window_list", "active_app", "list_apps", "ui_elements", "analyze_screen",
    "read_screen_text", "mss_screenshot", "run_command", "write_file", "inspect_file",
    "patch_json", "patch_file", "find_file", "move_files", "copy_files", "organize_desktop",
    "get_clipboard", "set_clipboard", "battery_status", "brightness_get", "brightness_set",
    "volume_mute", "volume_unmute", "resolve_video", "remember", "recall", "remind_me",
    "watch_window", "get_reminders", "routine", "describe_action", "ask_user", "done",
})
_SENDS_INPUT_RX = re.compile(r"sendkeys|sendinput|keybd_event|mouse_event|setcursorpos", re.I)


def step_input(action, param=""):
    """"input", "browser" or "" (see above). A command that opens something or
    sends keys itself is not a background command."""
    if action == "run_command" and (command_opens_something(param)
                                    or _SENDS_INPUT_RX.search(str(param or ""))):
        return "input"
    if action in _BACKGROUND_ACTIONS:
        return ""
    return "browser" if str(action).startswith("browser_") else "input"


_GENERIC = ToolSpec(name="unknown", base_confidence=0.6, base_reliability=0.6)


class ToolRegistry:
    """Metadata lookups + observed-reliability blending. Opens its own
    read-only-ish connection to memory.db (same established pattern as
    core/task_memory.py) so core/memory.py needs no changes."""

    OBS_MIN_SAMPLES = 5
    OBS_WEIGHT = 0.65

    def __init__(self, db_path=None):
        self.specs = dict(SPECS)
        self._lock = threading.Lock()
        self._conn = None
        try:
            if db_path is None:
                from .config import memory_db_path

                db_path = memory_db_path()
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
            self._conn.execute("PRAGMA busy_timeout=3000")
        except Exception as e:
            print(f"[ToolRegistry] stats db unavailable: {log_error(e)}")

    def get(self, name):
        return self.specs.get(name, _GENERIC)

    def settle(self, name):
        return self.get(name).settle

    def fallbacks(self, name):
        return self.get(name).fallback_tools

    def is_destructive(self, action, parameter="", resolve_path=None, enter_safe=False,
                       dialog_key_safe=False, untrusted=False, work_dirs=None, request="",
                       browser_submit=None):
        """Single source of truth for the confirmation gate. Mirrors (and
        can replace) AgentLoop._is_destructive. enter_safe: press_key Enter
        goes to an app this phase opened, in front, outside the
        browser/messaging/mail/terminal categories (Api.enter_target_is_safe).
        dialog_key_safe: press_key Enter/Delete inside the file dialog this
        phase's own dialog key opened (AgentLoop._own_dialog_key).
        untrusted: the task has taken in outside text (config UNTRUSTED
        CONTEXT FLAG). work_dirs: the user's work folders for file writes
        (None = only overwriting asks, the older rule, for callers that do
        not know them). request: the user's own request (a risky write target
        it names asks instead of being refused). browser_submit: the kind of
        browser_submit_kind for browser_press_key Enter ("search" never asks,
        "private" asks, "unknown" asks only when untrusted; None = not judged,
        the older rule: Enter always asks)."""
        if action == "run_command":
            # Read-only allowlist; anything else asks (RUN_COMMAND READ-ONLY ALLOWLIST).
            return command_needs_question(parameter, untrusted=untrusted)
        if action in FILE_WRITE_ACTIONS:
            try:
                path = write_target(action, parameter)
                if not path:
                    return False
                if callable(resolve_path):
                    path = resolve_path(path)
                exists = os.path.exists(os.path.expandvars(os.path.expanduser(path)))
                if work_dirs is None:
                    # Older rule: a new file is harmless, replacing one asks.
                    return exists or bool(untrusted) or bool(write_target_problem(path))
                return write_verdict(path, work_dirs, untrusted, exists, request)[0] != "ok"
            except Exception:
                return True
        if action in ("remember", "routine"):
            # remember: asks only while the task has taken in outside text;
            # routine: every save asks (Api._routine_save_preview words it).
            if action == "remember":
                return bool(untrusted)
            return routine_verb(parameter) == "save"
        if action in ("hotkey", "press_key", "browser_press_key") and is_send_chord(parameter):
            return True
        if action == "type_search":
            # Types, then presses Enter: judged like that Enter. MistAI's own
            # browser in front (browser_submit known): by the focused field,
            # like browser_press_key Enter; anywhere else like press_key
            # Enter (enter_safe: the phase's own non-risky app in front).
            if browser_submit is not None:
                return False if browser_submit == "search" else (
                    browser_submit == "private" or bool(untrusted))
            return not enter_safe
        # One canonical spelling for press_key, browser_press_key and hotkey.
        chord = normalize_chord(parameter)
        if action == "hotkey":
            # Enter and Delete through hotkey: judged like press_key Enter /
            # Delete (send chords such as ctrl+enter above).
            if chord in HOTKEY_ENTER_CHORDS:
                return not (enter_safe or dialog_key_safe)
            if chord in HOTKEY_DELETE_CHORDS:
                return not (dialog_key_safe and chord == "delete")
            return chord in _DANGEROUS_HOTKEYS
        if action in ("press_key", "browser_press_key"):
            if (action == "browser_press_key" and browser_submit is not None
                    and chord == "enter"):
                if browser_submit == "search":
                    return False
                return browser_submit == "private" or bool(untrusted)
            if action == "press_key" and enter_safe and chord == "enter":
                return False
            if action == "press_key" and dialog_key_safe and chord in ("enter", "delete"):
                return False
            return chord == "enter" or chord in HOTKEY_DELETE_CHORDS
        if action == "click_coords":
            # Raw pixels provide no semantic label from which to distinguish
            # a harmless control from Send/Delete/Buy. It is explicitly a
            # last-resort tool, so require confirmation at this boundary.
            return True
        if action in CLICK_FAMILY + ("browser_click",):
            # Text-targeted irreversible controls are safety-critical even
            # when a model chooses the manual flow instead of quick_message.
            text = str(parameter or "").split("|", 1)[0]
            return is_risky_control(text)
        return self.get(action).destructive

    def requires_confirmation(self, action, parameter="", resolve_path=None, enter_safe=False,
                              dialog_key_safe=False, untrusted=False, work_dirs=None,
                              request="", browser_submit=None):
        """Whether AgentLoop must ask before running this action.

        Most confirmation-worthy operations are destructive dynamically (for
        example only overwriting, not creating, a file). Some irreversible
        operations such as sending a message are metadata-driven. Keeping the
        decision here gives the loop one authoritative safety boundary.
        """
        spec = self.get(action)
        return spec.requires_confirmation or self.is_destructive(
            action, parameter, resolve_path=resolve_path, enter_safe=enter_safe,
            dialog_key_safe=dialog_key_safe, untrusted=untrusted, work_dirs=work_dirs,
            request=request, browser_submit=browser_submit,
        )

    # Title: the fixed reason id for a confirmation the gate asks, or ""
    def confirmation_reason(self, action, parameter="", resolve_path=None, enter_safe=False,
                            dialog_key_safe=False, untrusted=False, work_dirs=None,
                            request="", browser_submit=None, submit_label=""):
        """"" when requires_confirmation is False, else one id from the
        branch that asks (CONFIRMATION REASON IDS)."""
        if not self.requires_confirmation(
                action, parameter, resolve_path=resolve_path, enter_safe=enter_safe,
                dialog_key_safe=dialog_key_safe, untrusted=untrusted, work_dirs=work_dirs,
                request=request, browser_submit=browser_submit):
            return ""
        if action in SPEC_CONFIRM_REASONS and self.get(action).requires_confirmation:
            return SPEC_CONFIRM_REASONS[action]
        if action == "run_command":
            return command_confirm_reason(parameter, untrusted)
        if action in FILE_WRITE_ACTIONS:
            try:
                path = write_target(action, parameter)
                if callable(resolve_path):
                    path = resolve_path(path)
                exists = os.path.exists(os.path.expandvars(os.path.expanduser(path)))
                if work_dirs is None:
                    reason = ("overwrite" if exists else write_target_problem(path)
                              or ("untrusted" if untrusted else ""))
                else:
                    reason = write_verdict(path, work_dirs, untrusted, exists, request)[1]
            except Exception:
                reason = ""
            return "write_" + {"untrusted": "flagged"}.get(reason, reason or "unknown")
        if action == "remember":
            return "remember_flagged"
        if action == "routine":
            return "routine_save"
        if action in ("hotkey", "press_key", "browser_press_key") and is_send_chord(parameter):
            return "send_chord"
        if action == "type_search":
            if browser_submit == "private":
                return "browser_submit_" + (submit_label or "private")
            if browser_submit is not None:
                return "browser_submit_unknown_flagged"
            return "enter_key"
        chord = normalize_chord(parameter)
        if action == "hotkey":
            if chord in HOTKEY_ENTER_CHORDS:
                return "enter_key"
            if chord in HOTKEY_DELETE_CHORDS:
                return "delete_key"
            return "close_hotkey"
        if action in ("press_key", "browser_press_key"):
            if chord in HOTKEY_DELETE_CHORDS:
                return "delete_key"
            if action == "browser_press_key" and browser_submit == "private":
                return "browser_submit_" + (submit_label or "private")
            if action == "browser_press_key" and browser_submit is not None:
                return "browser_submit_unknown_flagged"
            return "browser_enter" if action == "browser_press_key" else "enter_key"
        if action == "click_coords":
            return "click_coords"
        if action in CLICK_FAMILY + ("browser_click",):
            return "risky_control"
        return "destructive_tool"

    # -- Learned reliability (design doc #7: statistics, not ML) -------------

    def observed(self, name):
        """(sample_count, success_rate) from the existing actions table."""
        if not self._conn:
            return 0, 0.0
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(success),0) FROM actions "
                    "WHERE action=?",
                    (name,),
                ).fetchone()
            n, s = row or (0, 0)
            return int(n), (float(s) / n if n else 0.0)
        except Exception:
            return 0, 0.0

    def reliability(self, name):
        """Prior blended with observed history once there's enough data.
        This is what makes 'strategy X keeps failing, prefer Y' emerge
        from real usage instead of hardcoding."""
        spec = self.get(name)
        n, rate = self.observed(name)
        if n < self.OBS_MIN_SAMPLES:
            return spec.base_reliability
        w = self.OBS_WEIGHT
        return round((1 - w) * spec.base_reliability + w * rate, 3)

    def describe(self, name):
        """One-line metadata summary, usable in prompts or logs."""
        s = self.get(name)
        flags = [
            f
            for f, on in (
                ("destructive", s.destructive),
                ("irreversible", not s.reversible),
                ("needs-confirm", s.requires_confirmation),
                ("needs-focus", s.requires_focus),
            )
            if on
        ]
        return (
            f"{name}: rel={self.reliability(name)} run~{s.expected_runtime}s "
            f"[{','.join(s.categories) or '-'}]"
            + (f" ({', '.join(flags)})" if flags else "")
            + (f" fallback->{'/'.join(s.fallback_tools)}" if s.fallback_tools else "")
        )
