"""The other ways a command empties a folder: what hooks/guard.py asks after its own recursive-delete rule.

The guard read `rm -r`, `Remove-Item -Recurse`, `rd /s` and `git rm -r`. The same delete has many
other spellings, and that rule passes them all. This module reads those: `find
-delete` and `find -exec rm`, a listing piped into a delete, `git clean`, `reset --hard`, and a whole-folder
`checkout`, `restore` or `stash` in the home, moving a protected folder away, `robocopy /MIR` and `rsync
--delete`, .NET's `Directory.Delete`, a broad wildcard in a protected folder, and `rmtree`-like calls in
Python, Node or Perl, inline or in the script file the command runs.

It reads text; it cannot know what a program works out as it runs. A target it can't read in program code is
let through, so this lowers the chance of an accident and does not rule one out. Copies I cannot delete do that.
"""
from __future__ import annotations

import ast
import os
import re

from body.machine import WINDOWS
from body.protect import is_folder, norm, real, there, under
from body.shell import Word, expand, glob_prefix, has_glob, is_flag, parse, plain, resolve, to_path, verb_of

SAFE_DELETE = os.path.join("scripts", "safe_delete.py")
DELETE_VERBS = {"rm", "remove-item", "ri", "del", "erase", "rd", "rmdir", "unlink", "shred"}
EMPTY_VERBS = {"clear-content", "clc", "truncate"}
MOVE_VERBS = {"mv", "move", "move-item", "mi", "rename-item", "ren", "rni"}
PS_LISTERS = {"get-childitem", "gci", "dir", "ls", "get-item", "gi"}
LISTERS = PS_LISTERS | {"find", "git"}
BROAD = re.compile(r"\*(\.\*|\.(md|txt|jsonl?|als|wav|mp3|flac))?")
PYTHONS = re.compile(r"(python|py)(\d(\.\d+)?)?w?")
FIND_START_FLAGS = {"-H", "-L", "-P"}
PS_VALUE_PARAMS = {"-filter", "-include", "-exclude", "-depth", "-attributes", "-erroraction", "-ea"}
MAX_SCRIPT = 400_000


# ------------------------------------------------------------------ judging a path
def tree(protected, p: str) -> str | None:
    """Why `p` and everything in it may not be deleted."""
    return protected.refusal(p) or protected.refusal(real(p, False))


def inside(protected, p: str) -> str | None:
    """Why things picked out from inside `p` may not be deleted."""
    return protected.refusal(p, glob=True) or protected.refusal(real(p, True), glob=True)


def holds(protected, p: str) -> str | None:
    """Why `p` may not be moved away or rolled back: it is a sealed folder, or it contains one."""
    for q in {norm(p), norm(real(p, False))}:
        for s in protected.sealed:
            if q == s:
                return f"{p} is protected"
            if under(s, q):
                return f"{p} contains {s}, which is protected"
    return None


def _operands(st, valued=()) -> list:
    out, k = [], 0
    while k < len(st.args):
        w = st.args[k]
        if w.text.lower() in valued:
            k += 2
            continue
        if not is_flag(w.text):
            out.append(w)
        k += 1
    return out


def _each(word, base, env):
    """(path, came from a wildcard) for every path a word names; None when it can't be read."""
    paths = resolve(word, base, env)
    if paths is None:
        return None
    return [(glob_prefix(p), True) if has_glob(p) else (p, False) for p in paths]


def dry(st) -> bool:
    """A run that only says what it would do."""
    low = [w.text.lower() for w in st.args]
    return any(t in ("-whatif", "-whatif:$true", "--dry-run") for t in low) or st.verb == "rsync" and any(
        re.fullmatch(r"-[a-z]*n[a-z]*", t) for t in low)


# ------------------------------------------------------------------ one rule per way of deleting
def _find(st, protected, env) -> str | None:
    if st.verb != "find" or st.mode != "bash":
        return None
    texts = [w.text for w in st.args]
    deletes = "-delete" in texts
    for k, t in enumerate(texts):
        if t in ("-exec", "-execdir", "-ok", "-okdir") and k + 1 < len(texts):
            verb = verb_of(texts[k + 1])
            deletes |= verb in DELETE_VERBS or verb in ("sh", "bash") and any(re.search(r"\brm\b", x) for x in texts[k + 2:])
    if not deletes:
        return None
    names = [texts[k + 1] for k, t in enumerate(texts[:-1]) if t in ("-name", "-iname")]
    if names and all(map(JUNK.fullmatch, names)):                      # nothing of value is called so
        return None
    starts = []
    for w in st.args:
        if w.text in FIND_START_FLAGS:
            continue
        if w.text.startswith("-") or w.text in ("(", "!"):
            break
        starts.append(w)
    found = [(st.cwd, False)] if not starts and st.cwd else []
    for w in starts:
        each = _each(w, st.cwd, env)
        if each is None:
            return (f"a find that deletes needs a folder the guard can read, and {plain(w.text)!r} is only known when "
                    f"the command runs; spell it out, or use {SAFE_DELETE}")
        found += each
    for p, _ in found:
        why = inside(protected, p)
        if why:
            return f"find would delete inside a protected place: {why}. Start it from the folder you mean"
    return None


def _piped_delete(stmts, k, protected, env, recursive) -> str | None:
    """`Get-ChildItem X | Remove-Item`, `ls X | xargs rm`: judged by where the listing looks."""
    st = stmts[k]
    if st.verb not in DELETE_VERBS | EMPTY_VERBS | MOVE_VERBS or dry(st):
        return None
    from_pipe = any(re.search(r"\$_|\$PSItem\b", w.text) for w in st.args) or st.piped_in and not _operands(st)
    if not from_pipe:
        return None
    for j in range(k - 1, max(-1, k - 9), -1):
        src = stmts[j]
        if src.verb not in LISTERS or src.verb == "find" and src.mode != "bash":
            continue
        if src.verb == "find":
            words = []
            for w in src.args:
                if w.text.startswith("-") or w.text in ("(", "!"):
                    break
                words.append(w)
        elif src.verb == "git":                     # git ls-files memory | xargs rm
            words = _operands(src)
            if not words or words[0].text != "ls-files":
                continue
            words = words[1:]
        else:
            words = _operands(src, PS_VALUE_PARAMS)
        found = [(src.cwd, False)] if not words and src.cwd else []
        for w in words:
            found += _each(w, src.cwd, env) or []
        for p, _ in found:
            why = inside(protected, p)
            if why:
                return f"the listing piped into this delete covers a protected place: {why}. Name the folder you mean"
        if found:
            return None
        break
    if recursive:
        return (f"a recursive delete fed by a pipe the guard can't read; name the paths, or use {SAFE_DELETE}, which "
                f"checks each one as it deletes")
    return None


def _wide_glob(st, protected, env) -> str | None:
    if st.verb not in DELETE_VERBS | EMPTY_VERBS or dry(st):
        return None
    for w in _operands(st):
        for p in resolve(w, st.cwd, env) or []:
            if not BROAD.fullmatch(os.path.basename(p)):
                continue
            folder = os.path.dirname(p)
            if not has_glob(folder) and any(under(norm(folder), s) for s in protected.sealed):
                return f"a wildcard delete across {folder}, which is protected; name the files"
    return None


def _git(st, protected, env, home, git_sub) -> str | None:
    if st.verb != "git":
        return None
    sub, args, repo = git_sub(st)
    if not repo or not under(norm(real(repo, True)), norm(real(home, True))):
        return None
    texts = [w.text for w in args]
    flags = "".join(t[1:] for t in texts if re.fullmatch(r"-[a-zA-Z]+", t))
    dash = texts.index("--") if "--" in texts else None
    specs = args[dash + 1:] if dash is not None else [w for w in args if not w.text.startswith("-")]
    note = "the home's files are my memory and the body commits them after every breath"
    if _own_repo(repo, home):
        return None
    if sub in ("checkout", "switch", "checkout-index") and ("f" in flags or {"--force", "--discard-changes"} & set(texts)):
        return f"git {sub} with force throws away every change that is not committed; {note}"
    if sub == "reset" and {"--hard", "--merge"} & set(texts):
        return f"git reset --hard in the home; {note}. To bring back one file, git restore that file"
    if sub == "clean" and ("f" in flags or "--force" in texts) and "n" not in flags and "--dry-run" not in texts:
        for w in specs or [None]:
            for p in [repo] if w is None else resolve(w, repo, env) or []:
                why = inside(protected, p)
                if why:
                    return f"git clean in the home: {why}"
        return None
    if sub in ("filter-repo", "filter-branch"):
        return f"git {sub} rewrites the home's history; {note}"
    if sub == "sparse-checkout" and texts[:1] in (["set"], ["init"]):
        return f"git sparse-checkout in the home takes folders out of the working tree; {note}"
    if sub == "stash" and (not texts or texts[0] in ("push", "save") or texts[0].startswith("-")) and dash is None:
        return f"git stash in the home takes every uncommitted file away; {note}"
    if sub == "restore" and "--staged" in texts and "--worktree" not in texts:
        return None
    if sub == "restore" or sub == "checkout" and not {"-b", "-B", "--orphan"} & set(texts):
        for w in specs:
            if m := re.match(r":(/|\([^)]*\)|!)", w.text):                  # git's own way to say: from the top
                w = Word(w.text[m.end():] or ".")
            for p in resolve(w, repo, env) or []:
                base = glob_prefix(p) if has_glob(p) else p
                if is_folder(base) and (holds(protected, base) or tree(protected, base)):
                    return f"git {sub} would roll back a whole protected folder ({base}); name the files"
    return None


def _own_repo(repo: str, home: str) -> bool:
    """True when `repo` lies in a repository nested in the home (a lane's clone, a worktree), not the home's own."""
    p, top = norm(real(repo, True)), norm(real(home, True))
    while under(p, top) and p != top:
        if there(os.path.join(p, ".git")):
            return True
        p = os.path.dirname(p)
    return False


def _move(st, protected, env) -> str | None:
    if st.verb not in MOVE_VERBS or dry(st):
        return None
    low = [w.text.lower() for w in st.args]
    named = any(t in ("-destination", "-t", "-newname") or t.startswith("--target-directory") for t in low)
    words = _operands(st, ("-destination", "-t", "-newname", "-filter", "-include", "-exclude", "-erroraction", "-ea"))
    sources = words if named or len(words) < 2 else words[:-1]
    for w in sources:
        for p in resolve(w, st.cwd, env) or []:
            if has_glob(p):
                folder = os.path.dirname(p)
                if BROAD.fullmatch(os.path.basename(p)) and not has_glob(folder) and norm(folder) in protected.sealed:
                    return f"moves everything out of {folder}, which is protected"
                continue
            why = holds(protected, p)
            if why:
                return f"moving it away empties a protected place: {why}"
    return None


def _tools(st, protected, env) -> str | None:
    """rimraf (often through npx), forfiles with a delete, rclone sync."""
    texts = [w.text for w in st.args]
    if st.verb in ("npx", "rimraf") and (st.verb == "rimraf" or "rimraf" in texts):
        words = [w for w in _operands(st) if w.text != "rimraf"]
    elif st.verb == "forfiles" and re.search(r"(?i)\b(del|rd|rmdir|erase)\b", " ".join(texts)):
        words = [st.args[k + 1] for k, t in enumerate(texts[:-1]) if t.lower() == "/p"]
    elif st.verb == "rclone" and texts[:1] in (["sync"], ["purge"], ["delete"]) and not dry(st):
        words = _operands(st)[-1:]
    else:
        return None
    for w in words:
        for p in resolve(w, st.cwd, env) or []:
            why = tree(protected, p)
            if why:
                return f"{st.verb} would delete there: {why}"
    return None


def _failed_cd(stmts, k, protected, home, recursive) -> str | None:
    """`cd misspelt; rm -rf *`: the cd fails and the delete runs where the command started."""
    st = stmts[k]
    if not recursive or st.after_and or st.verb not in DELETE_VERBS or not st.cwd or is_folder(st.cwd) or st.guest:
        return None
    if any(x.verb in ("mkdir", "md", "new-item", "ni", "git", "tar", "unzip", "cp", "python") for x in stmts[:k]):
        return None
    if any(has_glob(w.text) and not re.match(r"[a-zA-Z]:|[/\\~$]", w.text) for w in _operands(st)):
        return f"{st.cwd} does not exist, so the cd before this wildcard delete would fail and it would run where you started"
    return None


def _mirror(st, protected, env) -> str | None:
    v, low = st.verb, [w.text.lower() for w in st.args]
    if v == "robocopy":
        words = [w for w in st.args if not re.fullmatch(r"/{1,2}[a-zA-Z]+(:\S*)?", w.text) and not w.text.startswith("-")]
        flags = {t.lstrip("/") for t in low if t.startswith("/")}
        if flags & {"move", "mov"} and words:
            for p in resolve(words[0], st.cwd, env) or []:
                if holds(protected, p):
                    return f"robocopy /MOVE empties a protected place: {holds(protected, p)}"
        if not flags & {"mir", "purge"} or "l" in flags or len(words) < 2:
            return None
        dest = words[1]
    elif v == "tar" and "--remove-files" in low:
        for w in _operands(st):
            for p in resolve(w, st.cwd, env) or []:
                if holds(protected, p):
                    return f"tar --remove-files deletes what it packs: {holds(protected, p)}"
        return None
    elif v == "rsync" and any(t.startswith("--delete") for t in low) and not dry(st):
        words = _operands(st)
        if len(words) < 2 or re.match(r"[^/\\:]{2,}:", words[-1].text):
            return None
        dest = words[-1]
    else:
        return None
    for p in resolve(dest, st.cwd, env) or []:
        why = tree(protected, p)
        if why:
            return f"{v} would delete whatever the source lacks, and {why}"
    return None


NET_DELETE = re.compile(r"(?i)\[(?:System\.)?IO\.Directory\]::(Delete|Move)\s*\(\s*(?:'([^']*)'|\"([^\"]*)\"|(\$[\w:]+))"
                        r"|FileSystem\]::(DeleteDirectory)\s*\(\s*(?:'([^']*)'|\"([^\"]*)\"|(\$[\w:]+))"
                        r"|\(\s*(?:Get-Item|gi)\s+(?:-LiteralPath\s+|-Path\s+)?(?:'([^']*)'|\"([^\"]*)\"|([^\s'\")]+))\s*\)\.(Delete)\s*\(")


def dotnet(shown: str, cwd, protected, env) -> str | None:
    for m in NET_DELETE.finditer(shown):
        g = m.groups()
        what = next(x for x in (g[0], g[4], g[11]) if x)
        text = next((x for x in g[1:4] + g[5:8] + g[8:11] if x is not None), "")
        vals = expand(text, env)
        if vals is None:
            return f".NET {what} on {text}, which is only known when the command runs; use {SAFE_DELETE}"
        for v in vals:
            p = to_path(v, cwd, env)
            why = p and (holds(protected, p) if what.lower() == "move" else tree(protected, p))
            if why:
                return f".NET {what} refused: {why}"
    return None


PS_LISTED = re.compile(r"(?i)(?<![\w-])(?:get-childitem|gci|dir|ls|get-item|gi)\s[^|;(){}\n]*")


def each_deleted(shown: str, stmts, protected, env) -> str | None:
    """gci x -Recurse | % { $_.Delete() }: judged by where the listing looks."""
    if not re.search(r"(?i)(\$\w+|\))\.(delete|moveto)\s*\(", shown):
        return None
    start = next((st for st in stmts if st.mode == "ps"), None)
    listed = [x for m in PS_LISTED.finditer(shown) for x in parse(m[0], "ps", start.cwd, dict(env))] if start else []            # (gci x).Delete(), foreach ($f in gci x)
    for src in [*stmts, *listed]:
        if src.verb not in PS_LISTERS:
            continue
        found = [(src.cwd, False)] if not _operands(src, PS_VALUE_PARAMS) and src.cwd else []
        for w in _operands(src, PS_VALUE_PARAMS):
            found += _each(w, src.cwd, src.env or env) or []
        for p, _ in found:
            if why := inside(protected, p):
                return f".Delete() on what is listed there: {why}. Name the folder you mean"
    return None


# ------------------------------------------------------------------ deletes inside program code
PY_TREE = {"rmtree", "removedirs", "remove_tree"}
PY_MOVE = {"move", "rename", "replace"}
JUNK = re.compile(r"\*\.(tmp|temp|pyc|pyo|bak|swp|swo|orig|rej|log|part|crdownload|class|o)|__pycache__|\.DS_Store|Thumbs\.db|\*~|\.pytest_cache|\.ruff_cache")
HINT = re.compile(r"rmtree|unlink|os\.remove|removedirs|remove_tree|\.move\(|\.rename\(|\.replace\(|system\(|rmSync|rmdirSync|\brm\(|rimraf")
JS_LOOP = re.compile(r"of\s*\[([^\]]*)\]")
JS_CALL = re.compile(r"(?:rmSync|rmdirSync|renameSync|\brm|rimraf)\s*\(\s*(['\"`])([^'\"`$]*)\1")
PERL_CALL = re.compile(r"(?:rmtree|remove_tree)\s*\(?\s*(['\"])([^'\"$]*)\1")


def _own(p: str) -> str:
    return p.replace("/", "\\") if WINDOWS else p


def _fold(node, names: dict, depth: int = 0) -> str | None:
    """The string an expression stands for, when its parts are written in the code: literals, Path(), `/`,
    os.path.join, f-strings, expanduser, Path.home(), .parent, and names given such a value once."""
    if depth > 12 or node is None:
        return None
    go = lambda n: _fold(n, names, depth + 1)
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.JoinedStr):
        parts = [go(v.value) if isinstance(v, ast.FormattedValue) else go(v) for v in node.values]
        return None if any(p is None for p in parts) else "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
        a, b = go(node.left), go(node.right)
        if a is None or b is None:
            return None
        return os.path.join(a, b) if isinstance(node.op, ast.Div) else a + b
    if isinstance(node, ast.Attribute) and node.attr == "parent":
        a = go(node.value)
        return None if a is None else os.path.dirname(_own(a))
    if isinstance(node, ast.Call):
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        if name == "home" and not node.args:
            return "~"
        if name in ("resolve", "absolute", "expanduser", "as_posix") and not node.args and isinstance(f, ast.Attribute):
            return go(f.value)
        if name in ("Path", "PurePath", "WindowsPath", "join", "joinpath", "str", "expanduser", "abspath", "realpath", "fspath"):
            parts = [go(a) for a in node.args]
            if name == "joinpath":
                parts.insert(0, go(f.value))
            if not parts or any(p is None for p in parts):
                return None
            return os.path.join(*parts)
    return None


def _loop_deletes(node, names: dict) -> list[str]:
    """The folders a loop lists (glob, rglob, iterdir, os.walk, listdir, scandir) and deletes file by file."""
    if isinstance(node, ast.For):
        sources, body = [node.iter], node.body
    elif isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
        sources, body = [g.iter for g in node.generators], [node.elt]
    else:
        return []
    calls = [c for b in body for c in ast.walk(b) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)]
    if not any(c.func.attr in ("unlink", "rmtree") or c.func.attr in ("remove", "move")
               and getattr(c.func.value, "id", "") in ("os", "shutil") for c in calls):
        return []
    out = []
    for src in sources:
        for c in ast.walk(src):
            if not isinstance(c, ast.Call):
                continue
            f = c.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            owner = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
            if name in ("walk", "listdir", "scandir") and owner == "os":
                out.append(_fold(c.args[0], names) if c.args else ".")
            elif name in ("rglob", "glob", "iterdir") and owner != "glob" and isinstance(f, ast.Attribute):
                pat = _fold(c.args[0], names) if c.args else "*"
                if name == "iterdir" or pat and BROAD.fullmatch(os.path.basename(pat)):
                    out.append(_fold(f.value, names))
            elif name in ("glob", "iglob") and c.args:
                pat = _fold(c.args[0], names)
                if pat and BROAD.fullmatch(os.path.basename(pat)):
                    out.append(glob_prefix(_own(pat)))
    return [d for d in out if d]


def python_calls(code: str, file: str | None = None) -> list[tuple[str, str]]:
    """[(what, path or command)] for the deletes and moves in Python source whose target can be read."""
    try:
        mod = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return [("tree", m.group(2)) for m in PERL_CALL.finditer(code)]
    names: dict = {"__file__": file} if file else {}
    given: dict[str, int] = {}
    nodes = list(ast.walk(mod))
    assigns = [n for n in nodes if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)]
    for n in nodes:
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            given[n.id] = given.get(n.id, 0) + 1
    for n in sorted(assigns, key=lambda a: a.lineno):
        val = _fold(n.value, names)
        if val is not None and given.get(n.targets[0].id) == 1:
            names[n.targets[0].id] = val
    out = [("tree", d) for n in nodes for d in _loop_deletes(n, names)]
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        owner = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
        arg = _fold(n.args[0], names) if n.args else None
        if name in PY_TREE and arg:
            out.append(("tree", arg))
        elif name in PY_MOVE and owner in ("shutil", "os") and arg:
            out.append(("move", arg))
        elif name == "rename" and isinstance(f, ast.Attribute) and owner not in ("shutil", "os"):
            src = _fold(f.value, names)
            if src:
                out.append(("move", src))
        elif name == "system" and owner == "os" and arg:
            out.append(("shell", arg))
    return out


def _nodes(code: str) -> tuple[list, dict[str, str]]:
    """Every part of Python source, and the names in it that are given one text, once."""
    try:
        mod = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return [], {}
    nodes = list(ast.walk(mod))
    given = [n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
    names = {}
    for n in sorted((n for n in nodes if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)), key=lambda a: a.lineno):
        if (val := _fold(n.value, names)) is not None and given.count(n.targets[0].id) == 1:
            names[n.targets[0].id] = val
    return nodes, names


def python_paths(code: str) -> list[str]:
    """What Python source spells out that could be a place, whatever it does with it."""
    nodes, names = _nodes(code)
    found = (_fold(n, names) for n in nodes if isinstance(n, (ast.Constant, ast.BinOp, ast.Call, ast.JoinedStr)))
    return list(dict.fromkeys(t for t in found if t and len(t) < 500 and re.search(r"[\\/]|^\.|^~", t) and not re.search(r"[\0\n]", t)))


def python_imports(code: str) -> set[str]:
    """The modules that Python source takes in, by their whole names."""
    out = set()
    for n in _nodes(code)[0]:
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out |= {n.module} | {f"{n.module}.{a.name}" for a in n.names}
        elif isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str) \
                and (n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) in ("__import__", "import_module"):
            out.add(n.args[0].value)
    return out


def python_writes(code: str) -> list[str]:
    """The files that Python source writes to, replaces or takes away, where their names are written in it."""
    nodes, names = _nodes(code)
    out = []
    for n in nodes:
        if not isinstance(n, ast.Call):
            continue
        f, args = n.func, n.args
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        owner = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
        module = owner in ("os", "shutil", "io", "codecs")
        mode = next((k.value for k in n.keywords if k.arg == "mode"), args[1 if not isinstance(f, ast.Attribute) or module else 0] if len(args) > (
            1 if not isinstance(f, ast.Attribute) or module else 0) else None)
        at = None
        if name == "open" and isinstance(mode, ast.Constant) and re.search(r"[wax+]", str(mode.value)):
            at = args[0] if not isinstance(f, ast.Attribute) or module else f.value
        elif name in ("write_text", "write_bytes", "touch", "unlink", "chmod", "rename", "replace") and isinstance(f, ast.Attribute) and not module:
            at = f.value
        elif module and name in ("remove", "unlink", "truncate", "chmod"):
            at = args[0] if args else None
        elif module and name in ("copy", "copy2", "copyfile", "move", "rename", "replace", "copytree", "symlink", "link"):
            at = args[1] if len(args) > 1 else None
        if at is not None and (p := _fold(at, names)):
            out.append(p)
    return out


def _code(st, env):
    """(language, source text, the file it came from) for a statement that runs a program's text, or None."""
    v = st.verb
    lang = "py" if PYTHONS.fullmatch(v) else v if v in ("node", "perl") else None
    if not lang:
        return None
    opts = {"py": ("-c",), "node": ("-e", "--eval", "-p"), "perl": ("-e", "-E")}[lang]
    k = 0
    while k < len(st.args):
        w = st.args[k]
        if w.text in opts:
            return (lang, plain(st.args[k + 1].text), None) if k + 1 < len(st.args) else None
        if w.text in ("-X", "-W"):
            k += 2
            continue
        if w.text == "-m":
            return None
        if w.text == "-" or not w.text.startswith("-"):
            break
        k += 1
    if k < len(st.args) and st.args[k].text != "-":
        paths = resolve(st.args[k], st.cwd, env)
        if not paths or not paths[0].lower().endswith((".py", ".js", ".mjs", ".cjs", ".pl")):
            return None
        try:
            if os.path.getsize(paths[0]) > MAX_SCRIPT:
                return None
            with open(paths[0], encoding="utf-8", errors="replace") as f:
                return lang, f.read(), paths[0]
        except OSError:
            return None
    return (lang, st.heredoc, None) if st.heredoc else None


def _program(st, protected, env) -> str | None:
    got = _code(st, env)
    if not got or not HINT.search(got[1]):
        return None
    lang, code, file = got
    if lang == "py":
        calls = python_calls(code, file)
    else:
        rx = JS_CALL if lang == "node" else PERL_CALL
        calls = [("move" if "rename" in m.group(0) else "tree", m.group(2)) for m in rx.finditer(code)]
        if lang == "node" and re.search(r"rmSync|rmdirSync|\brm\(|rimraf", code):
            calls += [("tree", s) for m in JS_LOOP.finditer(code) for s in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))]
    where = f" (in {file})" if file else ""
    for what, text in calls:
        if what == "shell":
            for inner in parse(text, "cmd" if WINDOWS else "bash", st.cwd, dict(env)):
                if inner.verb in ("rd", "rmdir", "rm", "del") and inner.args:
                    for w in _operands(inner):
                        for p in resolve(w, inner.cwd, env) or []:
                            if not has_glob(p) and holds(protected, p):
                                return f"os.system deletes a protected place{where}: {holds(protected, p)}"
            continue
        p = to_path(text, st.cwd, env)
        if not p:
            continue
        why = holds(protected, p) if what == "move" else tree(protected, p)
        if why:
            return f"program code would {'move away' if what == 'move' else 'delete'} a protected place{where}: {why}"
    return None


# ------------------------------------------------------------------ all of them
def reason(stmts, k, protected, env, home, git_sub, recursive) -> str | None:
    """Why statement k would empty something protected, by any of the ways above; None when it would not."""
    st = stmts[k]
    return (_find(st, protected, env) or _piped_delete(stmts, k, protected, env, recursive)
            or _wide_glob(st, protected, env) or _git(st, protected, env, home, git_sub)
            or _move(st, protected, env) or _tools(st, protected, env) or _failed_cd(stmts, k, protected, home, recursive)
            or _mirror(st, protected, env) or _program(st, protected, env))


def wanted(st) -> bool:
    """Cheap first look, so an ordinary command costs nothing more."""
    v = st.verb
    return (v in DELETE_VERBS | EMPTY_VERBS | MOVE_VERBS
            or v in ("find", "git", "robocopy", "rsync", "tar", "node", "perl", "npx", "rimraf", "forfiles", "rclone")
            or bool(PYTHONS.fullmatch(v)))
