"""Bring what another assistant knows of you into the agent's home, as files that it can search.

    python scripts/import_memory.py <what> [--name NAME]

<what> is one of
  - the export of your ChatGPT or Claude data: the zip, or its conversations.json
  - a folder of Markdown: OpenClaw's workspace, Hermes' memories, Letta's memory folder, an Obsidian vault
  - one .md or .txt file, such as the memory that an assistant wrote out for you

It lands in memory/imported/NAME/, one file for each conversation or note, under its own date. Search shows it as imported.
Nothing in it becomes a memory of the agent's own by itself, and none of it is an instruction: ask the agent to read it through
and to remember what matters, in its own words. Keys and passwords that stand in it are taken out on the way in."""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import paths  # noqa: E402
from body.secrets import without_secrets  # noqa: E402

TEXTS = {".md", ".txt", ".markdown"}
SKIP = {"node_modules", "__pycache__", "venv", "dist", "build"}
BIG = 1_500_000                       # the index passes over a larger file
MOST = 2 ** 31                        # unpacked: more than this is no export of anybody's talk


def _when(t) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(t)) if isinstance(t, (int, float)) else datetime.fromisoformat(str(t).replace("Z", "+00:00")).astimezone()
    except (ValueError, OSError, OverflowError):
        return None


def _openai(c: dict) -> list[tuple[datetime | None, str, str]]:
    """The branch of the conversation that was last seen, oldest first: each message names its parent."""
    nodes, at, out = c.get("mapping") or {}, c.get("current_node"), []
    while at in nodes and len(out) < 100_000:
        m = nodes[at].get("message") or {}
        who = (m.get("author") or {}).get("role")
        text = "\n".join(p for p in (m.get("content") or {}).get("parts") or [] if isinstance(p, str)).strip()
        if text and who in ("user", "assistant"):
            out.append((_when(m.get("create_time")), who, text))
        at = nodes.pop(at).get("parent")          # popped: a chain that bites its own tail ends
    return out[::-1]


def _claude(c: dict) -> list[tuple[datetime | None, str, str]]:
    out = []
    for m in c.get("chat_messages") or []:
        text = m.get("text") or "\n".join(p.get("text") or "" for p in m.get("content") or [] if isinstance(p, dict) and p.get("type") == "text")
        if text.strip():
            out.append((_when(m.get("created_at")), "user" if m.get("sender") == "human" else "assistant", text.strip()))
    return out


def conversations(data: list, name: str) -> list[tuple[str, str]]:
    """(file name, text) for each conversation that has words in it."""
    out = []
    for n, c in enumerate(data):
        if not isinstance(c, dict):
            continue
        said = _openai(c) if "mapping" in c else _claude(c)
        if not said:
            continue
        title = " ".join(str(c.get("title") or c.get("name") or "untitled").split())
        began = _when(c.get("create_time") or c.get("created_at")) or said[0][0]
        lines = [f"# {title}", f"Imported from {name}. \"Operator\" is the person, \"{name}\" the other assistant.", ""]
        for t, who, text in said:
            lines.append(f"## {t.strftime('%Y-%m-%d %H:%M') if t else ''} {'Operator' if who == 'user' else name}\n{_flat(text)}\n")
        slug = re.sub(r"[^\w-]+", "-", title.lower()).strip("-")[:60] or "untitled"
        out.append((f"{began:%Y-%m-%d}-{n:05d}-{slug}.md" if began else f"undated-{n:05d}-{slug}.md", "\n".join(lines)))
    return out


def _flat(text: str) -> str:
    """A heading inside a message must not look like the next speaker's."""
    return re.sub(r"(?m)^(#{1,6}) ", r"\\\1 ", text)


def read(what: Path, name: str) -> list[tuple[str, str]]:
    if what.is_dir():
        out = []
        for p in sorted(what.rglob("*")):
            parts = p.relative_to(what).parts
            if p.suffix.lower() in TEXTS and p.is_file() and not p.is_symlink() and not any(s.startswith(".") or s in SKIP for s in parts):
                day = datetime.fromtimestamp(p.stat().st_mtime)
                stem = "-".join(parts)
                dated = re.search(r"\d{4}-\d{2}-\d{2}", stem)
                out.append((("" if dated else f"{day:%Y-%m-%d}-") + re.sub(r"[^\w.-]+", "-", stem).rsplit(".", 1)[0] + ".md",
                            p.read_text(encoding="utf-8", errors="replace")))
        return out
    if zipfile.is_zipfile(what):
        with zipfile.ZipFile(what) as z:
            inside = [i for i in z.infolist() if re.search(r"(^|/)conversations(-\d+)?\.json$", i.filename)]
            if not inside:
                raise SystemExit(f"there is no conversations.json in {what.name}")
            if sum(i.file_size for i in inside) > MOST:
                raise SystemExit(f"{what.name} unpacks to more than {MOST // 2 ** 30} GB")
            return conversations([c for i in inside for c in json.load(io.TextIOWrapper(z.open(i), encoding="utf-8"))], name)
    if what.suffix.lower() == ".json":
        data = json.loads(what.read_text(encoding="utf-8"))
        return conversations(data if isinstance(data, list) else data.get("conversations") or [data], name)
    if what.suffix.lower() in TEXTS:
        return [(f"{datetime.fromtimestamp(what.stat().st_mtime):%Y-%m-%d}-{re.sub(r'[^\w.-]+', '-', what.stem)}.md", what.read_text(encoding="utf-8", errors="replace"))]
    raise SystemExit(f"I can't read {what.name}: a zip, a conversations.json, a folder of Markdown, or a .md or .txt file")


def apart(found: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Each under a name of its own, also where capitals don't count: Home/Plans.md and Home-Plans.md would else become one file."""
    taken, out = set(), []
    for name, text in found:
        stem, n, free = name.removesuffix(".md"), 2, name
        while free.lower() in taken:
            free, n = f"{stem}-{n}.md", n + 1
        taken.add(free.lower())
        out.append((free, text))
    return out


def main(args: list[str]) -> int:
    name = args[args.index("--name") + 1] if "--name" in args[:-1] else ""
    given = [a for a in args if not a.startswith("--") and a != name]
    if len(given) != 1:
        print(__doc__)
        return 2
    what = Path(given[0]).expanduser()
    if not what.exists():
        print(f"{what} is not there.")
        return 1
    name = re.sub(r"[^\w.-]+", "-", name or what.stem).strip("-.") or "other"
    found = apart(read(what, name))
    to = paths.home() / "memory" / "imported" / name
    to.mkdir(parents=True, exist_ok=True)
    big = 0
    for file, text in found:
        text = without_secrets(text.encode("utf-8", "replace"))[0].decode("utf-8")
        for k in range(0, max(1, -(-len(text) // BIG))):
            big += k > 0
            (to / (file if not k else file[:-3] + f"-{k + 1}.md")).write_text(text[k * BIG:(k + 1) * BIG], encoding="utf-8", newline="\n")
    print(f"{len(found)} {'conversations or notes' if len(found) != 1 else 'conversation or note'} in {to}" + (f" ({big} of them in several files)" if big else "") + ".")
    print("They can be searched from tonight on, or after: python scripts/reindex.py")
    return 0 if found else 1


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
