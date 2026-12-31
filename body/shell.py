"""Reading a shell command well enough for the guard to judge what it does.

Not a shell. It splits a Bash, PowerShell or cmd command into statements and words the way those shells
mostly do, and opens the strings handed to `bash -c`, `powershell -Command`, `cmd /c`, `$(…)` and `…`
as commands of their own. It follows `cd` along the way, keeps heredoc and here-string bodies out of the
statements (they are text, not commands, unless a shell reads them), and turns the path spellings used
here (C:\\x, C:/x, /c/x, /tmp, ~, $HOME, $env:TEMP, %TEMP%) into the system's own. A word whose value only
the running shell would know ($i, $(…), a %VAR% it can't see) resolves to None; the guard decides what
that means. Why this exists: matching patterns against the whole command text refuses harmless commands,
such as deletes of scratch folders and `git rm -r --cached`.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from . import machine, paths
from .machine import WINDOWS, bare

SHELLS_BASH = {"bash", "sh", "zsh"}
SHELLS_PS = {"powershell", "pwsh"}
PREFIXES = {"do", "then", "else", "elif", "!", "time", "nohup", "sudo", "exec", "command", "builtin", "nice"}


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
    guest: bool = False                             # runs inside WSL: its pids are not Windows pids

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
        self.redir_op: str | None = None
        self.heredocs: list[tuple[str, bool, int]] = []  # (delimiter, strip tabs, statement index)

    def _reset_stmt(self, piped: bool = False) -> None:
        self.words, self.redirs, self.piped, self.and_ = [], [], piped, False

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
            self.stmts.append(Statement(self.words, self.redirs, self.piped, mode=self.mode, after_and=self.and_))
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
                self.and_ = c == "&"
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
                if s[self.i:self.i + 1] == "&":                  # >&2, 2>&1: a dup, no file
                    m = re.match(r"&(\d|-)?", s[self.i:])
                    self.i += m.end()
                    self.redirs.append((op + "&", None))
                    continue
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


LIST_PART = re.compile(r"""'[^']*'|"[^"$`]*"|[\w.:\\/-]+|\s*,\s*|\s+""")


def _is_literal_list(inner: str) -> bool:
    """('a','b'), (1, 2): only quoted strings, bare words, commas and spaces. Checked part by part, so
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


def parse(cmd: str, mode: str = "bash", cwd: str | None = None, env: dict | None = None,
          depth: int = 0) -> list[Statement]:
    """Every statement in `cmd`, nested ones included, each with the working directory it runs in.
    `env` maps lower-case variable names to their possible values and is extended by assignments."""
    env = env if env is not None else base_env(cwd)
    sc = _Scanner(cmd, mode)
    sc.run()
    out: list[Statement] = []
    nested_at: dict[int, list[tuple[str, str]]] = {}
    for idx, m, text in sc.nested:
        nested_at.setdefault(idx, []).append((m, text))
    for idx, st in enumerate(sc.stmts):
        for m, text in nested_at.pop(idx, []):
            if depth < 6:
                out += parse(text, m, cwd, env, depth + 1)
        _strip_prefixes(st, env, cwd)
        st.cwd = cwd
        out.append(st)
        cwd = _after_cd(st, cwd, env)
        if depth < 6:
            out += _inner_commands(st, env, depth)
    for chunks in nested_at.values():
        for m, text in chunks:
            if depth < 6:
                out += parse(text, m, cwd, env, depth + 1)
    return out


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
        elif low == "env" and len(words) > 1:
            words = words[1:]
        elif low == "timeout" and len(words) > 2 and re.fullmatch(r"\d+[smhd]?", words[1].text):
            words = words[2:]
        elif low == "xargs":
            words = words[1:]
            while words and words[0].text.startswith("-"):
                words = words[1:]
            st.piped_in = True
        else:
            break
    # PowerShell: $name = value
    if len(words) >= 3 and re.fullmatch(r"\$\w+", words[0].text) and words[1].text == "=":
        vals = [p for w in words[2:] for p in w.pieces]
        env[words[0].text[1:].lower()] = [v for p in vals for v in (expand(p, env) or [])]
    # bash: for VAR in a b c
    if len(words) >= 3 and words[0].text == "for" and words[2].text == "in":
        env[words[1].text.lower()] = [v for w in words[3:] for v in (expand(w.text, env) or [])]
    st.words = words


def _after_cd(st: Statement, cwd: str | None, env: dict) -> str | None:
    if st.verb not in ("cd", "set-location", "sl", "chdir", "pushd", "popd"):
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


def _inner_commands(st: Statement, env: dict, depth: int) -> list[Statement]:
    """The commands a statement hands to another shell: bash -c '…', powershell -Command '…', cmd /c …,
    iex '…', and a heredoc fed to a shell."""
    v = st.verb
    # Single quotes hid $ and % from the outer shell; the inner one expands them, so bring them back.
    args = [Word(plain(w.text), w.quoted, w.subst, [plain(p) for p in w.pieces]) for w in st.args]
    if v in SHELLS_BASH:
        for k, w in enumerate(args):
            if re.fullmatch(r"-[a-z]*c[a-z]*", w.text) and k + 1 < len(args):
                return parse(args[k + 1].text, "bash", st.cwd, env, depth + 1)
        if st.heredoc and not any(w.text.endswith((".sh", ".py")) for w in args):
            return parse(st.heredoc, "bash", st.cwd, env, depth + 1)
    if v in SHELLS_PS:
        for k, w in enumerate(args):
            low = w.text.lower()
            if len(low) >= 2 and "-command".startswith(low):
                rest = " ".join(x.text for x in args[k + 1:])
                if rest.strip() == "-" and st.heredoc:
                    rest = st.heredoc
                return parse(rest, "ps", st.cwd, env, depth + 1)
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
            inner = _inner_commands(Statement(rest, cwd=st.cwd, heredoc=st.heredoc), env2, depth + 1)
        else:
            inner = parse(" ".join(x.text for x in rest), "bash", st.cwd, env2, depth + 1) if rest else []
        for x in inner:
            x.guest = True
        return inner
    if v in ("iex", "invoke-expression") and args:
        return parse(args[0].text, "ps", st.cwd, env, depth + 1)
    return []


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


def expand(text: str, env: dict, limit: int = 32) -> list[str] | None:
    """Every value `text` can take once its variables are expanded; None if any variable is unknown."""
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
    for v in vals[:limit]:
        rest = expand(text[:m.start()] + v + text[m.end():], env, limit)
        if rest is None:
            return None
        out += rest
    return out[:limit]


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
    if re.match(r"^/mnt/[a-zA-Z](/|$)", t):               # WSL's spelling of a drive
        t = t[4:]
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
        if len(out) > 256:
            break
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
