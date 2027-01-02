"""One open file with all that the agent knows, for whoever has to read it without this runtime: another program, another computer, or somebody in ten years.

    python scripts/export.py FILE.zip             writes it
    python scripts/export.py FILE.zip --private   with the agent's private/ as well. It is the agent's own; ask it first
    python scripts/export.py --check FILE.zip     reads one through: whether every file is whole, and whether the message behind each quotation is in it

In it are the agent home as plain files, every message that came and went, and every run with its model, which the home's own history doesn't have. Keys are left
out, as is the search index, which is made from the rest. It is not locked: a backup is (scripts/backup.py), and that is the one to restore from."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import zipfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import lasting, paths, sync  # noqa: E402
from body.secrets import MAX_BYTES, classify, looks_like_secret, without_private_keys, without_secrets  # noqa: E402
from body.state import State  # noqa: E402

SKIP = {".git", "index", "node_modules", "__pycache__", ".venv", "venv"}
MANIFEST, MESSAGES, RUNS = "manifest.json", "records/messages.jsonl", "records/runs.jsonl"
README = """# An agent, in plain files

Exported on {at} by Perseverantia ({version}), a runtime for agents. Records are of form {form}.

- `home/`: what the agent is and knows. `home/AGENTS.md` says who it is and where things are. `FORMATS.md` beside this file explains each kind of file.
- `{messages}`: every message, one JSON object in each line. `to` is `agent` or `operator`; `own` is what Operator wrote themselves, without what was quoted or forwarded.
  A memory that rests on Operator's words (`said`) has the time of that message, which is its `at` here.
- `{runs}`: every run of a model, with the time, the model and what it cost.
- `{manifest}`: the SHA-256 of each file.

To go on with it in this runtime: put `home/` where the agent home is to be, and run `python scripts/setup.py`. To go on with it elsewhere: every file is text.
{left}"""


def files(home: Path, private: bool) -> Iterator[tuple[str, Path]]:
    """What belongs to the home: what its git knows or would take in; without git, all but what can be made again. A link comes too, and a folder that is a
    repository of its own, of which git says no more than the name."""
    code, out = sync._git(home, "-c", "core.quotepath=false", "ls-files", "-z", "-co", "--exclude-standard") if (home / ".git").exists() else (1, "")
    names = set(filter(None, out.split("\0"))) if code == 0 else {p.relative_to(home).as_posix() for p in home.rglob("*") if not SKIP & set(p.relative_to(home).parts)}
    for n in sorted(names):
        p = home / n
        if (p.is_file() or p.is_symlink() or code == 0 and p.is_dir()) and n.split("/")[0] not in SKIP and (private or not n.startswith("private/")):
            yield n, p


_NOT_IN_A_KEY = re.compile(rb"[^A-Za-z0-9_:./+=-]")


def _by_pieces(blob: bytes, size: int = 1_000_000) -> tuple[bytes, str, str]:
    """(without_secrets for a file that is too large to be looked through at once, the kinds that were found, what else in it may be one). It is cut where a line ends, or a
    word: in two halves of a key nobody would know it. A private key goes over many lines, so those are looked for in the whole."""
    for bom, wide in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):                  # what Windows PowerShell's `>` writes
        if blob.startswith(bom):
            text, kinds, maybe = _by_pieces(blob[2:].decode(wide, "replace").encode("utf-8", "replace"), size)
            return (bom + text.decode("utf-8", "replace").encode(wide) if kinds else blob), kinds, maybe
    blob, n = without_private_keys(blob)
    out, kinds, maybe, a = [], ["private key"] * bool(n), [], 0
    while a < len(blob):
        b = len(blob) if len(blob) - a <= size else blob.rfind(b"\n", a, a + size) + 1
        if not b:
            near = a + size - min(size // 2, 5000)
            b = max((m.end() for m in _NOT_IN_A_KEY.finditer(blob, near, a + size)), default=a + size)
        piece, kind = without_secrets(blob[a:b])
        out.append(piece)
        kinds += filter(None, kind.split(", "))
        maybe += filter(None, [looks_like_secret(piece)])
        a = b
    return b"".join(out), ", ".join(dict.fromkeys(kinds)), ", ".join(dict.fromkeys(maybe))


def messages(state: Path) -> Iterator[dict]:
    with State(state) as db:
        rows = [{"at": r["received"], "to": "agent", "channel": r["channel"], "text": r["text"], "own": _own(r["meta"]), "answered": r["answered_at"]} for r in db.conn.execute("SELECT * FROM inbox")]
        rows += [{"at": r["at"], "to": "operator", "channel": r["channel"], "text": r["text"], "file": r["file"]} for r in db.conn.execute("SELECT * FROM said")]
    yield from ({k: v for k, v in r.items() if v} for r in sorted(rows, key=lambda r: str(r["at"])))


def _cleaned(rows: Iterator[dict], kinds: list[str], maybe: dict[str, str]) -> Iterator[dict]:
    """Each text for itself, before it becomes JSON: there a line break is a backslash and an n, and what begins the next line no longer begins a word.
    `maybe` gets {when it is from: what may be a key and isn't surely one}."""
    for r in rows:
        for k, v in r.items():
            if isinstance(v, str) and len(v) >= 12:
                clean, found = without_secrets(v.encode("utf-8", "replace"))
                if found:
                    r[k] = clean.decode("utf-8", "replace")
                    kinds += [x for x in found.split(", ") if x not in kinds]
                if kind := looks_like_secret(clean):
                    maybe[str(r.get("at") or r.get("ended") or r.get("started") or "")[:16]] = kind
        yield r


def _own(meta: str | None) -> str:
    try:
        return str(json.loads(meta or "{}").get("own") or "")
    except (ValueError, AttributeError):
        return ""


def runs(state: Path) -> Iterator[dict]:
    with State(state) as db:
        for r in db.conn.execute("SELECT * FROM breaths ORDER BY id"):
            yield {k: r[k] for k in r.keys() if r[k] is not None and k != "id"}


def write(to: Path, home: Path, state: Path, private: bool = False) -> dict:
    """Write it. Returns {files, messages, runs, left: [what is not in it as it was, and why]}."""
    left, sums, n = [], {}, {}
    part = to.with_name(to.name + ".part")
    to.parent.mkdir(parents=True, exist_ok=True)

    def put(name: str, blob: bytes) -> None:
        z.writestr(zipfile.ZipInfo(name, datetime.now().timetuple()[:6]), blob, zipfile.ZIP_DEFLATED)
        sums[name] = hashlib.sha256(blob).hexdigest()
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            for name, p in files(home, private):
                if p.resolve() in (to.resolve(), part.resolve()):
                    continue
                if p.is_symlink() or p.is_dir():
                    left.append(f"home/{name}: left out, it is {'a link' if p.is_symlink() else 'a repository of its own'}")
                    continue
                try:
                    blob = p.read_bytes()
                except OSError as e:
                    left.append(f"{name}: it could not be read ({e.strerror or e})")
                    continue
                what, kind = classify(name, blob) or ("", "")
                if what == "unstage":
                    left.append(f"home/{name}: left out, it holds {kind}")
                    continue
                if what:
                    left.append(f"home/{name}: {f'{kind}, blacked out' if what == 'redact' else f'it may hold a {kind}; look before you pass this on'}")
                if not what and len(blob) > MAX_BYTES:
                    if b"\0" in blob[:8000] and blob[:2] not in (b"\xff\xfe", b"\xfe\xff"):
                        left.append(f"home/{name}: too large to be looked through for keys, and no text")
                    else:
                        blob, found, maybe = _by_pieces(blob)
                        if found:
                            left.append(f"home/{name}: {found}, blacked out")
                        if maybe:
                            left.append(f"home/{name}: it may hold a {maybe}; look before you pass this on")
                put(f"home/{name}", without_secrets(blob)[0] if what == "redact" else blob)
            n["files"] = len(sums)
            for name, rows in ((MESSAGES, messages(state)), (RUNS, runs(state))):
                found, maybe = [], {}
                lines = [json.dumps(r, ensure_ascii=False) for r in _cleaned(rows, found, maybe)]
                if found:
                    left.append(f"{name}: {', '.join(found)}, blacked out")
                if maybe:
                    left.append(f"{name}: {len(maybe)} may hold a key ({', '.join(f'{at}: {kind}' for at, kind in list(maybe.items())[:5])}{', …' if len(maybe) > 5 else ''}); look before you pass this on")
                put(name, ("\n".join(lines) + "\n").encode("utf-8", "replace") if lines else b"")
                n[Path(name).stem] = len(lines)
            if not private and (home / "private").is_dir():
                left.append("home/private/: left out, it is the agent's own (--private takes it in)")
            if (home / "index").is_dir():
                left.append("home/index/: left out, the search index is made again from the files")
            formats = RUNTIME / "docs" / "FORMATS.md"
            put("FORMATS.md", formats.read_bytes() if formats.is_file() else b"")
            put("README.md", README.format(at=f"{datetime.now():%Y-%m-%d %H:%M}", version=sync._git(RUNTIME, "describe", "--always", "--tags")[1].strip() or "?", form=lasting.VERSION, messages=MESSAGES, runs=RUNS,
                                           manifest=MANIFEST, left="\nLeft out, or to be looked at:\n" + "".join(f"- {x}\n" for x in left) if left else "").encode("utf-8"))
            z.writestr(MANIFEST, json.dumps({"format": lasting.VERSION, "at": datetime.now().isoformat(timespec="seconds"), **n, "sha256": sums}, indent=1))
        os.replace(part, to)
    finally:
        part.unlink(missing_ok=True)
    return {**n, "left": left}


def check(at: Path) -> list[str]:
    """What is wrong with one, and what it can't bear out."""
    wrong, plain = [], lambda t: " ".join(str(t).replace("’", "'").split()).lower()
    words = lambda said: re.sub(r"^… | …$", "", plain(said.get("words")))                  # of a very long sentence only a part was kept (body/state.py)
    with zipfile.ZipFile(at) as z:
        names = set(z.namelist())
        sums = json.loads(z.read(MANIFEST))["sha256"]
        for name, want in sums.items():
            if name not in names:
                wrong.append(f"{name} is missing")
            elif hashlib.sha256(z.read(name)).hexdigest() != want:
                wrong.append(f"{name} has been changed")
        wrong += [f"{name} is not in the list, so it was added later" for name in sorted(names - set(sums) - {MANIFEST})]
        theirs = [json.loads(ln) for ln in z.read(MESSAGES).decode("utf-8").split("\n") if ln.strip()]          # some signs that a message may hold end a line for splitlines()
        by = {}
        for m in theirs:
            if m["to"] == "agent":
                by.setdefault(str(m["at"])[:19], []).append(plain(m.get("own") or m.get("text") or ""))
        for name in sorted(n for n in names if re.fullmatch(r"home/memory/items/[^/]+\.json", n)):
            try:
                said = json.loads(z.read(name).decode("utf-8-sig")).get("said")
            except (ValueError, AttributeError):
                wrong.append(f"{name} can't be read")
                continue
            if isinstance(said, dict) and not any(words(said) in t for t in by.get(str(said.get("at"))[:19], [])):
                wrong.append(f"{name} quotes Operator, and the message of {said.get('at')} is not in the file")
    return wrong


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path)
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if os.environ.get("AGENT_BODY_BREATH"):
        print("This is Operator's to run: every message that they wrote is in it.")
        return 2
    paths.load_env()
    try:
        if a.check:
            wrong = check(a.file)
            print("\n".join(wrong) or "Every file in it is whole, and every quotation has its message.")
            return 1 if wrong else 0
        if a.file.exists():
            print(f"{a.file} is there already; choose another name.")
            return 2
        got = write(a.file, paths.home(), paths.state(), a.private)
        wrong = check(a.file)
    except (OSError, ValueError, KeyError, sqlite3.Error, zipfile.BadZipFile) as e:
        print(f"It didn't work: {e}")
        return 1
    print(f"{a.file}: {got['files']} files of the home, {got['messages']} messages, {got['runs']} runs. It is not locked: whoever has it can read all of it.")
    if got["left"]:
        print("Left out, or to be looked at:\n" + "\n".join(f"- {x}" for x in got["left"]))
    if wrong:
        print("And this is wrong with it:\n" + "\n".join(f"- {x}" for x in wrong))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
