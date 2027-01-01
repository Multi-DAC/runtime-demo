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
# The same behind a word of their own: `uv run x`
RUNNERS = {n: {"--with", "--with-editable", "--with-requirements", "--python", "-p", "--extra", "--group", "--only-group", "--directory", "--project", "--env-file", "--index",
               "--index-url", "--package", "-n", "--name", "--prefix", "--cwd", "-e", "--environment"}
           for n in ("uv", "poetry", "pipenv", "pdm", "hatch", "rye", "conda", "mamba", "micromamba", "pixi")}
THEN_A_WORD = {"timeout": r"[\d.]+[smhd]?", "chrt": r"\d+", "flock": r".*"}           # these name something else before the command
DEEPEST = 6
OPENS, CLOSES = {"if", "for", "while", "until", "case", "select"}, {"fi", "done", "esac"}
SPEAKS_SHELL = {"ssh-agent", "direnv", "conda", "brew", "opam", "fnm", "pyenv", "rbenv", "nodenv", "starship", "zoxide", "dircolors", "tput", "resize", "luarocks", "mise",
                "gpg-agent", "keychain", "atuin", "thefuck", "register-python-argcomplete"}
SAYS_COMPLETIONS = {"npm", "gh", "kubectl", "helm", "uv", "rustup", "pip", "docker", "deno", "poetry", "just", "gcloud", "minikube", "k3d", "kind", "flux"}


def _speaks_shell(st) -> bool:
    return st.verb in SPEAKS_SHELL or st.verb in SAYS_COMPLETIONS and any(re.fullmatch(r"(generate-shell-)?completions?", w.text) for w in st.args[:2])


class CantRead(ValueError):
    """What this runs isn't written in the command."""


@dataclass
class Word:
    text: str = ""            # as the shell would pass it: quotes removed, variables not yet expanded
    quoted: bool = False
    subst: bool = False        # held $(…) or `…`: its value exists only when the command runs
    pieces: list = field(default_factory=list)   # split at unquoted commas (PowerShell lists)
    bare: str | None = None    # what stands before the first quote: `D=` in D="x"; None when no part is quoted
    opens: bool = True         # it has a { that the shell would open: ~/{a,b}. Not one in quotes, as in '{"id": 1, "n": 2}'

    @property
    def assigns(self) -> re.Match | None:
        """NAME=…, as the shell sees it: the name and the = stand outside any quotes."""
        return re.match(r"([A-Za-z_]\w*)(\+?)=", self.text if self.bare is None else self.bare)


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
    env: dict | None = None                         # what the variables may hold as it runs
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
    def __init__(self, s: str, mode: str, start: int = 0, level: int = 0):
        """From `start`, to the end; or with a `level`, to the bracket that closes what was open there."""
        if level > 40:
            raise CantRead("commands inside commands, too deep to follow")
        self.s, self.mode, self.i, self.level = s, mode, start, level
        self.open, self.cases = 0, 0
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
        self.buf, self.pieces, self.piece, self.quoted, self.subst, self.started, self.bare, self.brace = [], [], [], False, False, False, None, False

    def _add(self, text: str) -> None:
        if self.mode == "ps" and not WINDOWS:            # there PowerShell takes either slash
            text = text.replace("\\", "/")
        self.buf.append(text)
        self.piece.append(text)
        self.started = True

    def _quote(self, text: str) -> None:
        self.bare = "".join(self.buf) if self.bare is None else self.bare
        self._add(text)
        self.quoted = True

    def flush_word(self) -> None:
        if self.started and self.mode == "bash" and not self.quoted and self.redir_op is None and all(w.text in PREFIXES for w in self.words):
            self.cases += {"case": 1, "esac": -1}.get("".join(self.buf), 0)
        if self.started:
            pieces = self.pieces + ["".join(self.piece)]
            w = Word("".join(self.buf), self.quoted, self.subst, [p for p in pieces if p != ""] or [""], self.bare, self.brace)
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

    def _matching(self, j: int) -> int:
        """Index of the bracket closing the one at j-1; len(s) if none. Read as the shell reads it: quotes, comments and heredocs in there may
        hold brackets of their own."""
        inner = _Scanner(self.s, self.mode, j, self.level + 1)
        inner.run()
        return min(inner.i, len(self.s))

    def _arithmetic(self, j: int) -> int:
        """For what follows `((`: the index after its `))`, or -1 when it is no sum but one subshell in another. A << in it is no heredoc."""
        depth, s, k = 2, self.s, j
        while k < len(s) and depth:
            depth += (s[k] == "(") - (s[k] == ")")
            k += 1
        if depth or s[k - 2] != ")":
            return -1
        for m in re.finditer(r"\$\((?!\()", s[j:k]):
            at = j + m.end()
            self.nested.append((len(self.stmts), "bash", s[at:self._matching(at)]))
        return k

    def _ansi(self, j: int) -> tuple[str, int]:
        """$'…': (what it stands for, the index after it). Here a \\' does not end it."""
        m = re.compile(r"((?:[^'\\]|\\.)*)'?", re.S).match(self.s, j)
        def one(e):
            c = e[1]
            if c[0] in "xuU" and len(c) > 1 or c[0] in "01234567":
                return chr(min(int(c.lstrip("xuU"), 8 if c[0] in "01234567" else 16), 0x10FFFF))
            return {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "v": "\v"}.get(c, c)
        return re.sub(r"(?s)\\([0-7]{1,3}|x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|.)", one, m[1]), m.end()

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
                self._quote(literal("".join(out)))   # single quotes expand nothing
                self.i = j + 1
            elif c == "$" and nxt == "'" and bash:
                text, self.i = self._ansi(self.i + 2)
                self._quote(literal(text))
            elif c == "$" and nxt == '"' and bash:
                self.i += 1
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
                    if bash and s.startswith("$((", j) and (k := self._arithmetic(j + 3)) > 0:
                        self.subst = True
                        out.append("$(…)")
                        j = k
                        continue
                    if ch == "$" and j + 1 < n and s[j + 1] == "(" and not cmd:
                        k = self._matching(j + 2)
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
                self._quote("".join(out))
                self.i = j + 1
            elif c == "@" and ps and not self.started and nxt in "'\"" and s[self.i + 2:self.i + 3] in ("\n", "\r"):
                close = "\n" + nxt + "@"
                k = s.find(close, self.i)
                k = n if k < 0 else k
                self.bodies.append((self.i, k + len(close)))
                self._quote(s[self.i + 3:k])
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
            elif bash and s.startswith("$((", self.i) and (k := self._arithmetic(self.i + 3)) > 0:
                self._add("$(…)")
                self.subst, self.i = True, k
            elif bash and c == nxt == "(" and not self.started and all(w.text in PREFIXES or w.text == "for" for w in self.words) \
                    and (k := self._arithmetic(self.i + 2)) > 0:
                self._add("((…))")
                self.i = k
            elif c == "$" and nxt == "(" and not cmd:
                k = self._matching(self.i + 2)
                self.nested.append((len(self.stmts), self.mode, s[self.i + 2:k]))
                self._add("$(…)")
                self.subst = True
                self.i = k + 1
            elif c == "$" and nxt == "{" and bash:
                k, j = s.find("}", self.i), s.find("$(", self.i)
                while 0 <= j < k:                                # ${x:-$(…)} runs what is in there
                    end = self._matching(j + 2)
                    self.nested.append((len(self.stmts), "bash", s[j + 2:end]))
                    k, j = s.find("}", end), s.find("$(", end)
                k = n if k < 0 else k
                self._add(s[self.i:k + 1])
                self.i = k + 1
            elif c == "@" and ps and nxt == "(":
                k = self._matching(self.i + 2)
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
            elif c == "(" and bash and self.buf and self.buf[-1] in tuple("!?*+@") and any(w.text not in PREFIXES and w.text not in ("time", "-p", "coproc") for w in self.words):
                k = self._matching(self.i + 1)               # rm -rf !(this|that). But time !(this) runs it
                self._literal_or_nested(s[self.i + 1:k]) if "$(" in s[self.i:k] or "`" in s[self.i:k] else self._add(s[self.i:k + 1])
                self.i = k + 1
            elif c == "(" and ps and (self.started or self.words):
                k = self._matching(self.i + 1)
                self._literal_or_nested(s[self.i + 1:k])
                self.i = k + 1
            elif c in "(){}":
                inside = "".join(self.buf)
                if c == "{" and (self.started or bash and nxt not in " \t\r\n") or c == "}" and inside.count("{") > inside.count("}"):
                    self._add(c)               # @{…}, {a,b}, {} and other braces that belong to a word
                    self.brace |= bash
                elif c == ")" and not self.open and self.level and not self.cases:
                    break
                else:
                    self.open += (c == "(") - (c == ")" and self.open > 0)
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
        if self.heredocs and not self.level:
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
    env[EXACT] = mode == "bash"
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
    last, dirs = None, []                            # what `cd -` and popd go back to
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
        inner = nested_at.pop(idx, [])
        for m, text in inner:                        # $(…) is a shell of its own; what stands in brackets in PowerShell is not
            sub = parse(text, m, cwd, dict(env) if m == "bash" else env, depth + 1, sure)
            for x in sub:
                x.inside |= st.inside
            out += sub
        _strip_prefixes(st, env, cwd, [text for _, text in inner])
        st.cwd, st.env = cwd, dict(env)
        fed = out[-1] if out else None
        out.append(st)
        if st.verb in CDS:
            if (st.after_and or st.after_or) and not chain:
                before, chain = cwd, True
            was, cwd = cwd, _after_cd(st, cwd, env, last, dirs)
            last = was
        out += _inner_commands(st, env, depth, sure, fed)
    for chunks in nested_at.values():
        for m, text in chunks:
            out += parse(text, m, cwd, env, depth + 1, sure)
    if not depth:                                    # in a loop, or a function, what is set further down may hold the next time round
        again = bool(re.search(r"\w\s*\(\)\s*\{|\bfunction\s+\w", cmd))
        for st in out:
            if st.env is not None and (again or st.inside):
                st.env = {k: v if not isinstance(v, list) or (now := env.get(k, v)) == v else [*v, *(x for x in now if x not in v)] if v and now else []
                          for k, v in {**env, **st.env}.items()}
    return out


CDS = {"cd", "set-location", "sl", "chdir", "pushd", "popd"}


DECLARES = {"export", "declare", "typeset", "local", "readonly"}
_SAFE_TEMP = re.compile(r"\s*mktemp\s+(?:-d|--directory)(?:\s+-t\s+[\w.-]+)?\s*")


def _assign(st: Statement, env: dict, name: str, text: str, inner: list[str], more: bool = False) -> None:
    """NAME=text. What may not happen, or holds only for a part, adds to what it may be; and a value that isn't written here makes it unknown."""
    name = key_of(name, env)
    if "$(…)" in text and text.strip() == "$(…)" and len(inner) == 1 and _SAFE_TEMP.fullmatch(inner[0]) and env.get("temp"):
        new = [os.path.join(env["temp"][0], "tmp.of-mktemp")]
    else:
        new = expand(text, env)
    if st.after_and or st.after_or or st.inside or st.groups or st.piped_in or more:
        new = None if new is None or name in env and not env[name] else [*new, *(v for v in env.get(name, []) if v not in new)]
    env[name] = new or []


def _ps_value(words: list, env: dict) -> list[str]:
    """What `$x = …` or `$x in …` holds, as far as it is written there: texts, lists of them, other variables, and Join-Path of those. A bare
    word is a command, whose result nobody knows yet."""
    first = words[0]
    if first.text.lower() == "join-path":
        said = [w for w in words[1:] if not re.fullmatch(r"(?i)-(path|childpath)", w.text)]
        held = [expand(w.text, env) if not w.subst and len(w.pieces) == 1 else None for w in said]
        if len(held) != 2 or None in held:
            return []
        return [os.path.join(a, b.lstrip("\\/")) for a in held[0] for b in held[1]]
    if any(w.subst for w in words) or not first.quoted and not re.match(r"[$\d,]", first.text):
        return []
    found = [expand(p, env) for w in words for p in w.pieces]
    return [] if None in found else [v for vals in found for v in vals]


def _strip_prefixes(st: Statement, env: dict, cwd: str | None, inner: list[str]) -> None:
    words = st.words
    held = 0                                             # NAME=value before a command holds for that command alone
    while held < len(words) and words[held].assigns:
        held += 1
    alone = held == len(words)
    while words:
        t = words[0].text
        low = t.lower()
        if low in PREFIXES and not words[0].quoted:
            words = words[1:]
        elif m := words[0].assigns:                                          # VAR=value, VAR+=value
            _assign(st, env, m[1], (f"${{{m[1]}}}" if m[2] else "") + t[m.end():], inner, more=not alone)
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
        elif name in RUNNERS and len(words) > 2 and words[1].text == "run":
            rest = words[2:]
            while rest and rest[0].text.startswith("-"):
                rest = rest[2 if rest[0].text in RUNNERS[name] else 1:]
                if words[len(words) - len(rest) - 1].text == "--":
                    break
            words = rest or words
            if not rest:
                break
        else:
            break
    # PowerShell: $name = value, with or without the spaces
    if st.mode == "ps" and words and (m := re.match(r"(\$\w+)=(?=.)", words[0].text)):
        words = [Word(m[1], False, False), Word("=", False, False),
                 Word(words[0].text[m.end():], words[0].quoted, words[0].subst, [words[0].text[m.end():]]), *words[1:]]
    if st.mode == "ps" and len(words) >= 3 and re.fullmatch(r"\$\w+", words[0].text) and words[1].text.lower() in ("=", "in", "+="):
        name, new = words[0].text[1:].lower(), _ps_value(words[2:], env)
        env[name] = [*new, *(v for v in env.get(name, []) if v not in new)] if new and (words[1].text != "=" or env.get(name)) else new
    # bash: for VAR in a b c
    if len(words) >= 3 and words[0].text == "for" and words[2].text == "in":
        found = [None if w.subst else expand(w.text, env) for w in words[3:]]
        env[key_of(words[1].text, env)] = [] if None in found else [v for vals in found for v in vals]
    if words and st.mode == "bash" and (v := verb_of(words[0].text)) in DECLARES | {"read", "unset", "mapfile", "readarray", "printf", "getopts", "let"}:
        for k, w in enumerate(words[1:], 1):
            if v in DECLARES and (m := w.assigns):
                _assign(st, env, m[1], w.text[m.end():], inner)
            elif v == "printf" and words[k - 1].text != "-v" or v == "getopts" and k != 2:
                continue
            elif v not in DECLARES and (m := re.match(r"[A-Za-z_]\w*", w.text)):       # it gets a value that isn't written here
                env[key_of(m[0], env)] = []
    st.words = words


def _after_cd(st: Statement, cwd: str | None, env: dict, last: str | None, dirs: list) -> str | None:
    if st.verb == "popd":
        return dirs.pop() if dirs and not st.args else None
    if st.verb == "pushd":
        dirs.append(cwd)
    args = [w for w in st.args if (not w.text.startswith("-") or w.text == "-") and w.text.lower() != "/d"]
    if not args:
        return env.get("home", [cwd])[0] if st.mode == "bash" else cwd
    if args[0].text == "-":
        return last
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
        return parse(st.wrapped, "bash", st.cwd, dict(env), depth + 1)
    v = st.verb
    own = env if v in ("eval", "iex", "invoke-expression") else dict(env)          # another shell keeps its variables to itself
    # Single quotes hid $ and % from the outer shell; the inner one expands them, so bring them back.
    args = [Word(plain(w.text), w.quoted, w.subst, [plain(p) for p in w.pieces]) for w in st.args]
    if v in SHELLS_BASH:
        for k, w in enumerate(args):
            if re.fullmatch(r"-[a-z]*c[a-z]*", w.text) and k + 1 < len(args):
                if args[k + 1].subst and re.fullmatch(r"\s*(\$\(.*\)|`.*`|\(…\))\s*", args[k + 1].text, re.S) or \
                        re.fullmatch(r"\s*\$\{?\w+\}?\s*", args[k + 1].text) and expand(args[k + 1].text, env) is None:
                    raise CantRead(f"{v} -c of text that is only known when it runs; run the command itself")
                return parse(args[k + 1].text, "bash", st.cwd, own, depth + 1)
        script = [w for w in args if not w.text.startswith(("-", "+"))]
        if (not script or any(w.text == "-s" for w in args)) and not any(w.text in ("--version", "--help", "-n") for w in args):
            text = _fed(st, before)
            return parse(text, "bash", st.cwd, own, depth + 1) if text else []
    if v == "eval":
        text = " ".join(plain(w.text) for w in st.args if w.text != "--")
        if any(w.subst for w in st.args):
            if before is not None and _speaks_shell(before):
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
                return parse(rest, "ps", st.cwd, own, depth + 1)
        k = 0
        while k < len(args) and args[k].text.startswith("-") and len(args[k].text) > 1 and not re.match(r"(?i)-f", args[k].text):
            k += 2 if re.match(r"(?i)-(ex|ep|v|w|if|inp|o|config|cus|ps|se)", args[k].text) else 1
        if k < len(args) and not re.match(r"(?i)-", args[k].text) and not args[k].text.lower().endswith(".ps1"):
            return parse(" ".join(x.text for x in args[k:]), "ps", st.cwd, own, depth + 1)          # without -Command the rest is one all the same
        if not args or args[-1].text == "-" or all(w.text.startswith("-") for w in args) and st.piped_in:
            text = _fed(st, before)
            return parse(text, "ps", st.cwd, own, depth + 1) if text else []
    if v == "cmd":
        for k, w in enumerate(args):
            if w.text.lower() in ("/c", "/k", "//c", "//k"):      # Git Bash doubles the slash
                return parse(" ".join(x.text for x in args[k + 1:]), "cmd", st.cwd, own, depth + 1)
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
    if v == "trap" and args and not args[0].text.startswith("-"):
        return parse(args[0].text, "bash", st.cwd, own, depth + 1)
    if v == "watch":
        k = 0
        while k < len(args) and args[k].text.startswith("-"):
            k += 2 if args[k].text in ("-n", "--interval", "-q", "--equexit") else 1
        return parse(" ".join(w.text for w in args[k:]), "bash", st.cwd, own, depth + 1)
    if v == "parallel" and any(w.text == ":::" for w in args):
        return parse(" ".join(w.text for w in args if not re.fullmatch(r":::+\+?", w.text)), "bash", st.cwd, own, depth + 1)
    if v == "ssh":                                    # to this very computer
        k = next((k for k, w in enumerate(args) if re.fullmatch(r"(?i)(?:ssh://)?(?:[^@/]+@)?(?:localhost|127\.\d+\.\d+\.\d+|\[?::1\]?)(?::\d+)?/?", w.text)), None)
        return parse(" ".join(w.text for w in args[k + 1:]), "bash", st.cwd, own, depth + 1) if k is not None and args[k + 1:] else []
    if v in ("start-process", "saps", "start") and st.mode == "ps":
        said, k = [], 0
        while k < len(args):
            low = args[k].text.lower()
            if low.startswith("-") and len(low) > 1 and not args[k].quoted:
                takes = any(n.startswith(low[1:]) for n in ("filepath", "argumentlist", "args"))
                if takes or any(n.startswith(low[1:]) for n in ("workingdirectory", "verb", "windowstyle", "redirectstandardoutput", "redirectstandarderror",
                                                                "redirectstandardinput", "credential", "environment")):
                    k += 1
                if takes and k < len(args):
                    said += args[k].pieces or [args[k].text]
            else:
                said += args[k].pieces or [args[k].text]
            k += 1
        return parse(" ".join(said), "ps", st.cwd, own, depth + 1) if len(said) > 1 else []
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
        **{k.lower(): [v] for k, v in e.items() if k.startswith("AGENT_") and v},            # a command of the breath has these too
        "home": [profile], "userprofile": [profile], "temp": [temp], "tmp": [temp], "tmpdir": [temp],
        "agent_home": [str(paths.home())],
        "agent_runtime": [str(paths.runtime())],
        "agent_repos": [str(paths.repos())],
        "agent_state_dir": [str(paths.state())],
    }
    if WINDOWS:
        env |= {"localappdata": [e.get("LOCALAPPDATA", os.path.join(profile, "AppData", "Local"))],
                "appdata": [e.get("APPDATA", os.path.join(profile, "AppData", "Roaming"))]}
    else:
        env |= {k.lower(): [e[k]] for k in ("USER", "LOGNAME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR") if e.get(k)}
    if cwd:
        env["pwd"] = [cwd]
    return env


EXACT = "\0exact"                    # in a table of variables: whether a shell reads it for which $d and $D are two


def key_of(name: str, env: dict) -> str:
    """Where a variable stands in the table. The names of the system's own are in capitals, and stand there in small letters."""
    return name.lower() if not env.get(EXACT) or name == name.upper() else "$" + name


VAR = re.compile(r"\$\{(\w+)\}|\$(?:env:)?(\w+)|%(\w+)%|\$\{(\w+):?-([^{}$`%]*)\}", re.I)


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
    name = key_of(next(g for g in m.groups() if g), env)
    vals = env.get(name)
    if m[4]:                             # ${x:-y}: y, if nothing gives x a value
        vals = [m[5]] if name not in env and m[4] not in os.environ else vals and [*vals, m[5]]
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
    """~/{a,b}/x is two paths, and so on inwards and to the right. [] when there is none to open. Raises OverflowError when they are too many."""
    m = re.search(r"\{([^{}]*,[^{}]*)\}|\{(\d{1,4}|[A-Za-z])\.\.(\d{1,4}|[A-Za-z])(?:\.\.\d+)?\}", text)
    if not m:
        return []
    if m.group(1) is not None:
        parts = m.group(1).split(",")
    elif not (m.group(2) + m.group(3)).isdigit():
        a, b = sorted(map(ord, (m.group(2)[0], m.group(3)[0])))
        parts = [chr(n) for n in range(a, b + 1)]
    else:
        a, b = int(m.group(2)), int(m.group(3))
        parts = [str(n) for n in range(min(a, b), min(max(a, b), min(a, b) + limit) + 1)]
    out = []
    for x in parts:
        whole = text[:m.start()] + x + text[m.end():]
        out += _braces(whole, limit) or [whole]
        if len(out) > 1024:
            raise OverflowError
    return out


def resolve(word: Word, cwd: str | None, env: dict) -> list[str] | None:
    """Every path a word can name, or None when the guard cannot know it."""
    if word.subst:
        return None
    out = []
    pieces = word.pieces or [word.text]
    # the quotes may stand around another part of the word ("$HOME"/{a,b}), so it is read both ways
    try:
        opened = _braces(word.text) if word.opens else []
    except (OverflowError, RecursionError):
        return None
    pieces = (pieces if word.quoted else []) + opened if opened else pieces
    for piece in pieces:
        vals = expand(piece, env)
        if vals is None:
            return None
        for v in vals:
            p = to_path(re.sub(r"\[[\^!]?[^\]\[]*(?:\[:\w+:\][^\]\[]*)+\]", "?", v), cwd, env)           # [[:alpha:]] is one of many, and so is ?
            if p is None:
                return None
            out.append(plain(p))
    return out


def has_glob(text: str) -> bool:
    return bool(re.search(r"[*?]|\[[^\]/\\]+\]|[!@+]\(", text))


def glob_prefix(path: str) -> str:
    """The directory a glob's matches all live under: everything before the first wildcard component."""
    parts = path.split(os.sep)
    keep = []
    for part in parts:
        if has_glob(part):
            break
        keep.append(part)
    return os.sep.join(keep) or (path[:3] if WINDOWS else "/")
