"""Reading a shell command well enough for the guard to judge what it does.

Not a shell. It splits a Bash, PowerShell or cmd command into statements and words the way those shells
mostly do, and opens the strings handed to `bash -c`, `powershell -Command`, `cmd /c`, `$(…)` and `…`
as commands of their own. It follows `cd` along the way, keeps heredoc and here-string bodies out of the
statements (they are text, not commands, unless a shell reads them), and turns the path spellings used
here (C:\\x, C:/x, /c/x, /tmp, ~, $HOME, $env:TEMP, %TEMP%) into the system's own. A word whose value only
the running shell would know ($i, $(…), a %VAR% it can't see) resolves to None; the guard decides what
that means. A command nested too deep to follow, or text that a shell is fed and that isn't written here, raises
CantRead, which the guard takes for a no. Why this exists: matching patterns against the whole command text refuses harmless commands,
such as deletes of scratch folders and `git rm -r --cached`.
"""
from __future__ import annotations

import functools
import os
import re
from dataclasses import dataclass, field

from . import machine, paths, protect
from .machine import WINDOWS, bare

SHELLS_BASH = {"bash", "sh", "zsh"}
SHELLS_PS = {"powershell", "pwsh"}
PREFIXES = {"do", "then", "else", "elif", "if", "while", "until", "!", "{"}
# Programs that run the rest of their line as a command, and those of their options that take a word of their own
WRAPPERS = {
    "time": {"-f", "-o", "--format", "--output"}, "nohup": set(), "setsid": set(), "builtin": set(), "winpty": set(), "busybox": set(), "caffeinate": {"-t", "-w"},
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-T", "-r", "-t", "-U", "-D", "-R", "--user", "--group", "--chdir", "--host", "--prompt"},
    "doas": {"-u", "-C"}, "exec": {"-a"}, "command": set(), "nice": {"-n", "--adjustment"}, "ionice": {"-c", "-n", "-p", "--class", "--classdata"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"}, "timeout": {"-k", "-s", "--kill-after", "--signal"},
    "env": {"-u", "--unset", "-C", "--chdir"}, "chrt": set(), "flock": {"-w", "-E", "--timeout"},
    "xargs": {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "--max-args", "--max-procs", "--max-lines", "--delimiter", "--arg-file", "--replace"},
}
THEN_A_WORD = {"timeout": r"[\d.]+[smhd]?", "chrt": r"\d+", "flock": r".*"}           # these name something else before the command
DEEPEST = 6
OPENS, CLOSES = {"if", "for", "while", "until", "case", "select"}, {"fi", "done", "esac"}
SPEAKS_SHELL = {"ssh-agent", "direnv", "conda", "brew", "opam", "fnm", "pyenv", "rbenv", "nodenv", "starship", "zoxide", "dircolors", "tput", "resize", "luarocks"}


class CantRead(ValueError):
    """What this runs isn't written in the command."""


@dataclass
class Word:
    text: str = ""            # as the shell would pass it: quotes removed, variables not yet expanded
    quoted: bool = False
    subst: bool = False        # held $(…) or `…`: its value exists only when the command runs
    pieces: list = field(default_factory=list)   # split at unquoted commas (PowerShell lists)


@dataclass
class Statement:
    words: list
    redirects: list = field(default_factory=list)   # [(op, Word)]
    piped_in: bool = False                          # fed by a pipe (or by xargs)
    cwd: str | None = None                          # where it runs, when that is known
    heredoc: str | None = None
    mode: str = "bash"
    after_and: bool = False                         # joined to the one before by &&: runs only if that worked
    after_or: bool = False                          # by ||: only if it didn't
    groups: tuple = ()                              # the ( … ) it stands in: a cd in one ends with it
    guest: bool = False                             # runs inside WSL: its pids are not Windows pids
    inside: bool = False                            # of an if, a loop or a case
    xargs: bool = False                             # what comes through the pipe are its arguments, not its text
    wrapped: str = ""                               # a command given as one string: env -S '…'

    @property
    def verb(self) -> str:
        return verb_of(self.words[0].text) if self.words else ""

    @property
    def args(self) -> list:
        return self.words[1:]


DOLLAR, PERCENT = "\x01", "\x02"      # $ and % inside single quotes: kept out of variable expansion


def literal(text: str) -> str:
    return text.replace("$", DOLLAR).replace("%", PERCENT)


def plain(text: str) -> str:
    """A word's text as typed, for messages and final paths."""
    return text.replace(DOLLAR, "$").replace(PERCENT, "%")


def verb_of(text: str) -> str:
    return bare(re.split(r"[\\/]", text)[-1])


def is_flag(text: str) -> bool:
    """-x, and on Windows /x as well. Not /*: that is everything on the disk."""
    return text.startswith("-") or WINDOWS and bool(re.fullmatch(r"/[A-Za-z?]", text))


class _Scanner:
    def __init__(self, s: str, mode: str):
        self.s, self.mode, self.i = s, mode, 0
        self.stmts: list[Statement] = []
        self.nested: list[tuple[int, str, str]] = []     # (statement index, mode, text) for $(…) and `…`
        self.bodies: list[tuple[int, int]] = []          # spans of heredoc / here-string bodies
        self._reset_stmt()
        self._reset_word()
        self.groups, self.opened = (), 0
        self.redir_op: str | None = None
        self.heredocs: list[tuple[str, bool, int]] = []  # (delimiter, strip tabs, statement index)

    def _reset_stmt(self, piped: bool = False) -> None:
        self.words, self.redirs, self.piped, self.and_, self.or_ = [], [], piped, False, False

    def _reset_word(self) -> None:
        self.buf, self.pieces, self.piece, self.quoted, self.subst, self.started = [], [], [], False, False, False

    def _add(self, text: str) -> None:
        if self.mode == "ps" and not WINDOWS:            # there PowerShell takes either slash
            text = text.replace("\\", "/")
        self.buf.append(text)
        self.piece.append(text)
        self.started = True

    def flush_word(self) -> None:
        if self.started:
            pieces = self.pieces + ["".join(self.piece)]
            w = Word("".join(self.buf), self.quoted, self.subst, [p for p in pieces if p != ""] or [""])
            if self.redir_op is not None:
                self.redirs.append((self.redir_op, w))
                self.redir_op = None
            else:
                self.words.append(w)
        self._reset_word()

    def end_stmt(self, piped_next: bool = False) -> None:
        self.flush_word()
        if self.redir_op is not None:                    # `2>&1`-style ops carry no target
            self.redirs.append((self.redir_op, None))
            self.redir_op = None
        if self.words or self.redirs:
            self.stmts.append(Statement(self.words, self.redirs, self.piped, mode=self.mode, after_and=self.and_, after_or=self.or_,
                                        groups=self.groups))
        self._reset_stmt(piped_next)

    def _matching(self, j: int, open_: str, close: str) -> int:
        """Index of the bracket closing the one at j-1, skipping quoted text; len(s) if none."""
        depth, s = 1, self.s
        while j < len(s):
            c = s[j]
            if c in "'\"":
                k = s.find(c, j + 1)
                j = len(s) if k < 0 else k + 1
                continue
            if c == open_:
                depth += 1
            elif c == close:
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return len(s)

    def _read_heredocs(self) -> None:
        """At a line end with heredocs pending: their bodies follow, one per delimiter, in order."""
        s = self.s
        for delim, strip, idx in self.heredocs:
            start, lines = self.i, []
            while self.i < len(s):
                end = s.find("\n", self.i)
                end = len(s) if end < 0 else end
                line = s[self.i:end].rstrip("\r")
                self.i = end + 1
                if (line.lstrip("\t") if strip else line) == delim:
                    break
                lines.append(line)
            self.bodies.append((start, self.i))
            if idx < len(self.stmts):
                self.stmts[idx].heredoc = "\n".join(lines)
        self.heredocs = []

    def run(self) -> None:
        s, n = self.s, len(self.s)
        bash, ps, cmd = self.mode == "bash", self.mode == "ps", self.mode == "cmd"
        while self.i < n:
            c = s[self.i]
            nxt = s[self.i + 1] if self.i + 1 < n else ""
            if c in " \t\r":
                self.flush_word()
                self.i += 1
            elif c == "\n":
                self.end_stmt()
                self.i += 1
                if self.heredocs:
                    self._read_heredocs()
            elif c == "#" and not self.started and not cmd:      # a comment, to the end of the line
                end = s.find("\n", self.i)
                self.i = n if end < 0 else end
            elif c == "'" and not cmd:
                j = self.i + 1
                out = []
                while j < n:
                    if s[j] == "'":
                        if ps and j + 1 < n and s[j + 1] == "'":
                            out.append("'")
                            j += 2
                            continue
                        break
                    out.append(s[j])
                    j += 1
                self._add(literal("".join(out)))     # single quotes expand nothing
                self.quoted = True
                self.i = j + 1
            elif c == '"':
                j = self.i + 1
                out = []
                while j < n and s[j] != '"':
                    ch = s[j]
                    if bash and ch == "\\" and j + 1 < n and s[j + 1] in '"\\$`':
                        out.append(s[j + 1])
                        j += 2
                        continue
                    if ps and ch == "`" and j + 1 < n:
                        out.append(s[j + 1])
                        j += 2
                        continue
                    if ch == "$" and j + 1 < n and s[j + 1] == "(" and not cmd:
                        k = self._matching(j + 2, "(", ")")
                        self.nested.append((len(self.stmts), self.mode, s[j + 2:k]))
                        self.subst = True
                        out.append("$(…)")
                        j = k + 1
                        continue
                    if bash and ch == "`":
                        k = s.find("`", j + 1)
                        k = n if k < 0 else k
                        self.nested.append((len(self.stmts), "bash", s[j + 1:k]))
                        self.subst = True
                        out.append("`…`")
                        j = k + 1
                        continue
                    out.append(ch)
                    j += 1
                self._add("".join(out))
                self.quoted = True
                self.i = j + 1
            elif c == "@" and ps and not self.started and nxt in "'\"" and s[self.i + 2:self.i + 3] in ("\n", "\r"):
                close = "\n" + nxt + "@"
                k = s.find(close, self.i)
                k = n if k < 0 else k
                self.bodies.append((self.i, k + len(close)))
                self._add(s[self.i + 3:k])
                self.quoted = True
                self.i = k + len(close)
            elif c == "\\" and bash:
                if nxt == "\n":
                    self.i += 2
                else:
                    self._add(nxt)
                    self.i += 2
            elif c == "`" and ps:
                if nxt in ("\n", "\r"):
                    self.i += 2 if nxt == "\n" else 3
                else:
                    self._add(nxt)
                    self.i += 2
            elif c == "`" and bash:
                k = s.find("`", self.i + 1)
                k = n if k < 0 else k
                self.nested.append((len(self.stmts), "bash", s[self.i + 1:k]))
                self._add("`…`")
                self.subst = True
                self.i = k + 1
            elif c == "^" and cmd:
                self._add(nxt)
                self.i += 2
            elif c == "$" and nxt == "(" and not cmd:
                k = self._matching(self.i + 2, "(", ")")
                self.nested.append((len(self.stmts), self.mode, s[self.i + 2:k]))
                self._add("$(…)")
                self.subst = True
                self.i = k + 1
            elif c == "$" and nxt == "{" and bash:
                k = s.find("}", self.i)
                k = n if k < 0 else k
                self._add(s[self.i:k + 1])
                self.i = k + 1
            elif c == "@" and ps and nxt == "(":
                k = self._matching(self.i + 2, "(", ")")
                self._literal_or_nested(s[self.i + 2:k])
                self.i = k + 1
            elif c == "&" and nxt == "&" or c == "|" and nxt == "|":
                self.end_stmt()
                self.and_, self.or_ = c == "&", c == "|"
                self.i += 2
            elif c == "|":
                self.end_stmt(piped_next=True)
                self.i += 1
            elif c == ";":
                self.end_stmt()
                self.i += 1
            elif c == "&" and nxt == ">":
                self.flush_word()
                op = "&>>" if s[self.i + 2:self.i + 3] == ">" else "&>"
                self.redir_op = op
                self.i += len(op)
            elif c == "&":
                self.end_stmt()
                self.i += 1
            elif c == "(" and ps and (self.started or self.words):
                k = self._matching(self.i + 1, "(", ")")
                self._literal_or_nested(s[self.i + 1:k])
                self.i = k + 1
            elif c in "(){}":
                inside = "".join(self.buf)
                if c == "{" and self.started or c == "}" and inside.count("{") > inside.count("}"):
                    self._add(c)               # @{…} and other braces that belong to a word
                else:
                    self.end_stmt()
                    if bash and c == "(":
                        self.opened += 1
                        self.groups += (self.opened,)
                    elif bash and c == ")":
                        self.groups = self.groups[:-1]
                self.i += 1
            elif c == "<" and nxt == "<" and bash:
                if s[self.i + 2:self.i + 3] == "<":            # <<< here-string: the next word is input
                    self.flush_word()
                    self.redir_op = "<<<"
                    self.i += 3
                    continue
                self.flush_word()
                j = self.i + 2
                strip = j < n and s[j] == "-"
                j += 1 if strip else 0
                while j < n and s[j] in " \t":
                    j += 1
                m = re.match(r"""(['"]?)([^\s'";|&<>()]+)\1""", s[j:])
                if m:
                    self.heredocs.append((m.group(2), strip, len(self.stmts)))
                    j += m.end()
                self.i = j
            elif c == "<":
                self.flush_word()
                self.redir_op = "<"
                self.i += 1
            elif c == ">":
                fd = ""
                if self.started and not self.quoted and "".join(self.buf) in ("1", "2", "3", "4", "5", "6", "*"):
                    fd = "".join(self.buf)
                    self._reset_word()
                self.flush_word()
                op = fd + (">>" if nxt == ">" else ">")
                self.i += 2 if nxt == ">" else 1
                if bash and s[self.i:self.i + 1] == "|":         # >| writes over what is there
                    self.i += 1
                m = re.match(r"&(?:(?:\d+|-)(?![^\s;|&<>()])|(?=\s*$))", s[self.i:]) if s[self.i:self.i + 1] == "&" else None
                if m:                                            # >&2, 2>&1: a dup, no file
                    self.i += m.end()
                    self.redirs.append((op + "&", None))
                    continue
                if s[self.i:self.i + 1] == "&":                  # >&name writes both into a file
                    self.i += 1
                self.redir_op = op
            elif c == ",":
                self.pieces.append("".join(self.piece))
                self.piece = []
                self.buf.append(c)
                self.started = True
                self.i += 1
            else:
                self._add(c)
                self.i += 1
        self.end_stmt()
        if self.heredocs:
            self._read_heredocs()

    def _literal_or_nested(self, inner: str) -> None:
        """A parenthesised PowerShell argument: a literal list ('a','b') joins the word as pieces; anything
        else is an expression whose value only the shell knows, and its commands are read as commands."""
        if _is_literal_list(inner):
            for m in re.finditer(r"""'([^']*)'|"([^"]*)"|([\w.:\\/-]+)""", inner):
                val = literal(m.group(1)) if m.group(1) is not None else next(g for g in m.groups() if g is not None)
                if self.started:
                    self.pieces.append("".join(self.piece))
                    self.piece = []
                self.buf.append(val)
                self.piece.append(val)
                self.started = True
            self.quoted = True
        else:
            self.nested.append((len(self.stmts), self.mode, inner))
            self._add("(…)")
            self.subst = True


LIST_PART = re.compile(r"""'[^']*'|"[^"$`]*"|-?\d[\d.]*(?![\w.])|\s*,\s*|\s+""")


def _is_literal_list(inner: str) -> bool:
    """('a','b'), (1, 2): only quoted strings, numbers, commas and spaces; a bare word is a command. Checked part by part, so
    the time is linear: a single nested-quantifier regex hung for minutes on long PowerShell expressions."""
    pos = 0
    for m in LIST_PART.finditer(inner):
        if m.start() != pos:
            return False
        pos = m.end()
    return pos == len(inner)


def visible(cmd: str, mode: str = "bash") -> str:
    """The command with heredoc and here-string bodies cut out: what the command line itself says."""
    sc = _Scanner(cmd, mode)
    sc.run()
    out, last = [], 0
    for a, b in sorted(sc.bodies):
        out.append(cmd[last:a])
        last = max(last, b)
    out.append(cmd[last:])
    return "".join(out)


def branches(stmts: list[Statement]) -> bool:
    """Whether a cd in here may not happen, or hold only for a part: then the command is read a second time, without it."""
    return any(st.verb in CDS and (st.after_and or st.after_or or st.inside) for st in stmts)


def parse(cmd: str, mode: str = "bash", cwd: str | None = None, env: dict | None = None,
          depth: int = 0, sure: bool = False) -> list[Statement]:
    """Every statement in `cmd`, nested ones included, each with the working directory it runs in.
    `env` maps lower-case variable names to their possible values and is extended by assignments.
    `sure`: a cd that may not happen (`x && cd y`, one inside an if or a loop) counts only for what runs if it did."""
    if depth > DEEPEST:
        raise CantRead("commands inside commands, too deep to follow")
    env = env if env is not None else base_env(cwd)
    sc = _Scanner(cmd, mode)
    sc.run()
    out: list[Statement] = []
    nested_at: dict[int, list[tuple[str, str]]] = {}
    for idx, m, text in sc.nested:
        nested_at.setdefault(idx, []).append((m, text))
    subshells: list[tuple[int, str | None]] = []     # (its number, the folder it began in)
    blocks: list[str | None] = []                    # the folder that each open if, for, … began in
    chain = False                                    # a cd after && holds; `before` is where it was without it
    before = cwd
    for idx, st in enumerate(sc.stmts):
        while subshells and subshells[-1][0] not in st.groups:
            cwd, chain = subshells.pop()[1], False
        subshells += [(g, cwd) for g in st.groups if g not in [n for n, _ in subshells]]
        if chain and not st.after_and:
            cwd, chain = (before if sure else cwd), False
        first = st.words[0].text if st.words and not st.words[0].quoted and mode == "bash" else ""
        if first in OPENS:
            blocks.append(cwd)
        elif first in CLOSES and blocks:
            was = blocks.pop()
            cwd = was if sure else cwd
        st.inside = bool(blocks)
        for m, text in nested_at.pop(idx, []):
            out += parse(text, m, cwd, env, depth + 1, sure)
        _strip_prefixes(st, env, cwd)
        st.cwd = cwd
        fed = out[-1] if out else None
        out.append(st)
        if st.verb in CDS:
            if (st.after_and or st.after_or) and not chain:
                before, chain = cwd, True
            cwd = _after_cd(st, cwd, env)
        out += _inner_commands(st, env, depth, sure, fed)
    for chunks in nested_at.values():
        for m, text in chunks:
            out += parse(text, m, cwd, env, depth + 1, sure)
    return out


CDS = {"cd", "set-location", "sl", "chdir", "pushd", "popd"}


def _strip_prefixes(st: Statement, env: dict, cwd: str | None) -> None:
    words = st.words
    while words:
        t = words[0].text
        low = t.lower()
        if low in PREFIXES and not words[0].quoted:
            words = words[1:]
        elif re.fullmatch(r"[A-Za-z_]\w*=.*", t) and not words[0].quoted:   # VAR=value
            name, _, val = t.partition("=")
            env[name.lower()] = expand(val, env) or []
            words = words[1:]
        elif (name := verb_of(t)) in WRAPPERS and len(words) > 1:
            rest, valued = words[1:], WRAPPERS[name]
            if name == "command" and rest[0].text in ("-v", "-V") or name == "time" and st.mode != "bash":
                break
            while rest and (rest[0].text.startswith("-") or name == "env" and re.fullmatch(r"[A-Za-z_]\w*=.*", rest[0].text)):
                opt = rest[0].text
                if name == "env" and (opt in ("-S", "--split-string") and len(rest) > 1 or opt.startswith(("-S", "--split-string="))):
                    st.wrapped = " ".join(([opt.partition("=")[2] if opt.startswith("--") else opt[2:]] if opt not in ("-S", "--split-string") else [])
                                          + [plain(w.text) for w in rest[1:]])
                    rest = []
                    break
                if name == "env" and opt in ("-C", "--chdir") or name == "sudo" and opt in ("-D", "--chdir"):
                    raise CantRead(f"{name} {opt} runs a command in another folder; use cd")
                rest = rest[2:] if opt in valued else rest[1:]
                if opt == "--":
                    break
            if rest and name in THEN_A_WORD and re.fullmatch(THEN_A_WORD[name], rest[0].text):
                rest = rest[1:]
            if name == "xargs":
                st.piped_in = st.xargs = True
            words = rest
        else:
            break
    # PowerShell: $name = value, with or without the spaces
    if st.mode == "ps" and words and (m := re.match(r"(\$\w+)=(?=.)", words[0].text)):
        words = [Word(m[1], False, False), Word("=", False, False),
                 Word(words[0].text[m.end():], words[0].quoted, words[0].subst, [words[0].text[m.end():]]), *words[1:]]
    if len(words) >= 3 and re.fullmatch(r"\$\w+", words[0].text) and words[1].text == "=":
        vals = [p for w in words[2:] for p in w.pieces]
        env[words[0].text[1:].lower()] = [v for p in vals for v in (expand(p, env) or [])]
    # bash: for VAR in a b c
    if len(words) >= 3 and words[0].text == "for" and words[2].text == "in":
        env[words[1].text.lower()] = [v for w in words[3:] for v in (expand(w.text, env) or [])]
    st.words = words


def _after_cd(st: Statement, cwd: str | None, env: dict) -> str | None:
    if st.verb not in CDS:
        return cwd
    if st.verb == "popd":
        return None
    args = [w for w in st.args if (not w.text.startswith("-") or w.text == "-") and w.text.lower() != "/d"]
    if not args:
        return env.get("home", [cwd])[0] if st.mode == "bash" else cwd
    if args[0].text == "-":
        return None
    paths = resolve(args[0], cwd, env)
    return paths[0] if paths and len(paths) == 1 else None


def _fed(st: Statement, before: Statement | None) -> str:
    """The text a shell with no script is given to run: a here-string, a heredoc, or what an echo before the pipe says."""
    for op, w in st.redirects:
        if op == "<<<" and w is not None and not w.subst:
            return plain(w.text)
    if st.heredoc:
        return st.heredoc
    if not st.piped_in or any(op == "<" for op, _ in st.redirects):
        return ""
    if before is not None and not any(w.subst for w in before.args):
        if before.verb in ("echo", "printf", "write-output") or not before.args and len(before.words) == 1 and before.words[0].quoted:
            return " ".join(plain(w.text) for w in (before.args or before.words) if not re.fullmatch(r"-[neE]+", w.text)).replace("\\n", "\n")
        if before.verb == "cat" and before.heredoc and not before.args:
            return before.heredoc
    raise CantRead("a shell that is fed by a pipe, with text that isn't in the command; save it to a file, look at it, then run the file")


def _inner_commands(st: Statement, env: dict, depth: int, sure: bool = False, before: Statement | None = None) -> list[Statement]:
    """The commands a statement hands to another shell: bash -c '…', eval, powershell -Command '…', cmd /c …,
    iex '…', and what a shell without a script is fed."""
    parse = functools.partial(_parse, sure=sure)
    if st.wrapped:
        return parse(st.wrapped, "bash", st.cwd, env, depth + 1)
    v = st.verb
    # Single quotes hid $ and % from the outer shell; the inner one expands them, so bring them back.
    args = [Word(plain(w.text), w.quoted, w.subst, [plain(p) for p in w.pieces]) for w in st.args]
    if v in SHELLS_BASH:
        for k, w in enumerate(args):
            if re.fullmatch(r"-[a-z]*c[a-z]*", w.text) and k + 1 < len(args):
                if args[k + 1].subst and re.fullmatch(r"\s*(\$\(.*\)|`.*`|\(…\))\s*", args[k + 1].text, re.S) or \
                        re.fullmatch(r"\s*\$\{?\w+\}?\s*", args[k + 1].text) and expand(args[k + 1].text, env) is None:
                    raise CantRead(f"{v} -c of text that is only known when it runs; run the command itself")
                return parse(args[k + 1].text, "bash", st.cwd, env, depth + 1)
        script = [w for w in args if not w.text.startswith(("-", "+"))]
        if (not script or any(w.text == "-s" for w in args)) and not any(w.text in ("--version", "--help", "-n") for w in args):
            text = _fed(st, before)
            return parse(text, "bash", st.cwd, env, depth + 1) if text else []
    if v == "eval":
        text = " ".join(plain(w.text) for w in st.args if w.text != "--")
        if any(w.subst for w in st.args):
            if before is not None and before.verb in SPEAKS_SHELL:
                return []
            raise CantRead("eval of text that is only known when it runs; run the command itself")
        if (known := expand(text, env)) is None:
            raise CantRead("eval of text that is only known when it runs; run the command itself")
        return [x for one in known for x in parse(one, "bash", st.cwd, env, depth + 1)]
    if v in SHELLS_PS:
        for k, w in enumerate(args):
            low = w.text.lower()
            if len(low) >= 2 and "-command".startswith(low):
                rest = " ".join(x.text for x in args[k + 1:])
                if rest.strip() == "-" and st.heredoc:
                    rest = st.heredoc
                return parse(rest, "ps", st.cwd, env, depth + 1)
        if not args or args[-1].text == "-" or all(w.text.startswith("-") for w in args) and st.piped_in:
            text = _fed(st, before)
            return parse(text, "ps", st.cwd, env, depth + 1) if text else []
    if v == "cmd":
        for k, w in enumerate(args):
            if w.text.lower() in ("/c", "/k", "//c", "//k"):      # Git Bash doubles the slash
                return parse(" ".join(x.text for x in args[k + 1:]), "cmd", st.cwd, env, depth + 1)
    if v == "wsl":                                    # Windows paths are /mnt/c there, and ~ is not this profile
        k = 0
        while k < len(args) and args[k].text.startswith("-"):
            k += 2 if args[k].text in ("-d", "--distribution", "-u", "--user", "--cd") else 1
        env2 = {**env, "home": [r"\\wsl\home"]}
        rest = args[k:]
        if rest and verb_of(rest[0].text) in SHELLS_BASH:
            inner = _inner_commands(Statement(rest, cwd=st.cwd, heredoc=st.heredoc), env2, depth + 1, sure)
        else:
            inner = parse(" ".join(x.text for x in rest), "bash", st.cwd, env2, depth + 1) if rest else []
        for x in inner:
            x.guest = not x.words or not x.words[0].text.lower().endswith(".exe")       # a Windows program is one there too
        return inner
    if v in ("iex", "invoke-expression"):
        if not args and not st.piped_in:
            return []
        text = next((w.text for w in args if not w.text.startswith("-")), "") if args else _fed(st, before)
        if any(w.subst for w in args) or expand(text, env) is None and re.fullmatch(r"\$[\w:]+", text):
            raise CantRead("Invoke-Expression of text that is only known when it runs; run the command itself")
        return parse(text, "ps", st.cwd, env, depth + 1)
    return []


_parse = parse


def is_encoded(st: Statement) -> bool:
    """powershell -EncodedCommand: base64 the guard cannot read."""
    if st.verb not in SHELLS_PS:
        return False
    for w in st.args:
        low = w.text.lower()
        if low in ("-e", "-ec", "-enc") or len(low) >= 4 and "-encodedcommand".startswith(low):
            return True
    return False


# ------------------------------------------------------------------ paths
def base_env(cwd: str | None) -> dict:
    e, profile, temp = os.environ, machine.profile(), machine.temp()
    env = {
        "home": [profile], "userprofile": [profile], "temp": [temp], "tmp": [temp], "tmpdir": [temp],
        "agent_home": [str(paths.home())],
        "agent_runtime": [str(paths.runtime())],
        "agent_repos": [str(paths.repos())],
    }
    if WINDOWS:
        env |= {"localappdata": [e.get("LOCALAPPDATA", os.path.join(profile, "AppData", "Local"))],
                "appdata": [e.get("APPDATA", os.path.join(profile, "AppData", "Roaming"))]}
    else:
        env |= {k.lower(): [e[k]] for k in ("USER", "LOGNAME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR") if e.get(k)}
    if cwd:
        env["pwd"] = [cwd]
    return env


VAR = re.compile(r"\$\{(\w+)\}|\$(?:env:)?(\w+)|%(\w+)%", re.I)


def expand(text: str, env: dict, limit: int = 256) -> list[str] | None:
    """Every value `text` can take once its variables are expanded; None if any variable is unknown, or there are more values
    than anyone would look through, or one that is longer than any path."""
    if len(text) > 100_000 and VAR.search(text):
        return None
    if "$(…)" in text or "`…`" in text or "(…)" in text:
        return None
    m = VAR.search(text)
    if not m:                            # ${x:-/}, $@, $*: the shell makes something of them, and it isn't said what
        return None if re.search(r"\$[{@*#?!-]", text) else [text]
    name = next(g for g in m.groups() if g).lower()
    vals = env.get(name)
    if not vals:
        return None
    out: list[str] = []
    for v in vals:
        rest = expand(text[:m.start()] + v.replace("$", DOLLAR).replace("%", PERCENT) + text[m.end():], env, limit - len(out))
        if rest is None or len(out) + len(rest) > limit:
            return None
        out += rest
    return [plain(x) if x != text else x for x in out]


def to_path(text: str, cwd: str | None, env: dict) -> str | None:
    """One spelling of a path as an absolute, normalised one of this system; None when it is relative to an unknown folder."""
    t = text.strip()
    if not t:
        return None
    profile = (env.get("home") or [os.path.expanduser("~")])[0]
    if t == "~" or t.startswith(("~/", "~\\")):
        t = profile + t[1:]
    if WINDOWS:
        return _to_windows(t, cwd, env)
    if t.startswith("~"):                                # another user's
        t = os.path.expanduser(t)
    if os.path.isabs(t):
        return os.path.normpath(t)
    return None if cwd is None else os.path.normpath(os.path.join(cwd, t))


def _to_windows(t: str, cwd: str | None, env: dict) -> str | None:
    if m := re.match(r"^(?:/mnt|/cygdrive|/proc/cygdrive)(?=/[a-zA-Z](/|$))", t):               # WSL's spelling of a drive, and Cygwin's
        t = t[m.end():]
    t = protect.unmasked(t)
    m = re.match(r"^/([a-zA-Z])(/|$)", t)
    if m:
        t = f"{m.group(1).upper()}:\\" + t[3:]
    elif t == "/tmp" or t.startswith("/tmp/"):
        if not env.get("temp"):                          # the command has set it to something the reader can't know
            return None
        t = env["temp"][0] + t[4:]
    t = t.replace("/", "\\")
    if re.match(r"^[a-zA-Z]:\\", t) or t.startswith("\\\\"):
        return os.path.normpath(t)
    if re.match(r"^[a-zA-Z]:$", t):
        return t.upper() + "\\"
    if t.startswith("\\"):                               # \x on the current drive
        return os.path.normpath((cwd or "C:")[:2] + t)
    if cwd is None:
        return None
    return os.path.normpath(os.path.join(cwd, t))


def _braces(text: str, limit: int = 64) -> list[str]:
    """~/{a,b}/x is two paths, and so on inwards and to the right. [] when there is none to open."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}|\{(\d{1,4})\.\.(\d{1,4})\}", text)
    if not m:
        return []
    if m.group(1) is not None:
        parts = m.group(1).split(",")
    else:
        a, b = int(m.group(2)), int(m.group(3))
        parts = [str(n) for n in range(min(a, b), min(max(a, b), min(a, b) + limit) + 1)]
    out = []
    for x in parts:
        whole = text[:m.start()] + x + text[m.end():]
        out += _braces(whole, limit) or [whole]
        if len(out) > 1024:
            raise CantRead("braces that stand for more names than can be looked through")
    return out


def resolve(word: Word, cwd: str | None, env: dict) -> list[str] | None:
    """Every path a word can name, or None when the guard cannot know it."""
    if word.subst:
        return None
    out = []
    pieces = word.pieces or [word.text]
    # the quotes may stand around another part of the word ("$HOME"/{a,b}), so it is read both ways
    pieces = (pieces if word.quoted else []) + opened if (opened := _braces(word.text)) else pieces
    for piece in pieces:
        vals = expand(piece, env)
        if vals is None:
            return None
        for v in vals:
            p = to_path(v, cwd, env)
            if p is None:
                return None
            out.append(plain(p))
    return out


def has_glob(text: str) -> bool:
    return bool(re.search(r"[*?]|\[[^\]/\\]+\]", text))


def glob_prefix(path: str) -> str:
    """The directory a glob's matches all live under: everything before the first wildcard component."""
    parts = path.split(os.sep)
    keep = []
    for part in parts:
        if has_glob(part):
            break
        keep.append(part)
    return os.sep.join(keep) or (path[:3] if WINDOWS else "/")
