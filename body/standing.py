"""The rules that Operator gave, memory/standing.md, and what became of them.

The file is the agent's to keep, in Operator's words. What is taken back goes below a heading of its own there, with the day and the reason; it is not
put before the agent any more, and can still be found. And since a line is easily just deleted, the body writes into the daily log when a rule comes and when one
goes: so there is always an answer to the question since when something holds, or why it no longer does."""
from __future__ import annotations

import re
from pathlib import Path

from . import daylog, store

FILE = Path("memory") / "standing.md"
BACK = "Taken back"
_BACK = re.compile(rf"^(#+)\s*{BACK}\b.*$", re.I | re.M)
_WHEN = re.compile(r"[\s.;,(]*\btaken back\b\D{0,12}(\d{4}-\d\d-\d\d)?", re.I)


def split(text: str) -> tuple[str, str]:
    """(what holds, what was taken back)."""
    m = _BACK.search(text)
    if not m:
        return text.strip(), ""
    after = re.search(rf"^#{{1,{len(m[1])}}}\s", text[m.end():], re.M)       # the next heading of its rank: what stands there holds. One of a lower rank belongs to it
    end = m.end() + after.start() if after else len(text)
    held, more = split(text[:m.start()] + text[end:])
    return held, "\n".join(filter(None, (text[m.end():end].strip(), more)))


def read(home: Path) -> tuple[str, str]:
    try:
        return split((home / FILE).read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return "", ""


def points(text: str) -> list[str]:
    """Each rule, with the lines that go on with it."""
    out: list[str] = []
    fresh = True
    for ln in text.splitlines():
        if not ln.strip() or ln.startswith("#"):
            fresh = True
        elif fresh or re.match(r"\s*(?:[-*+]|\d+[.)])\s", ln):
            out.append(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln).strip())
            fresh = False
        else:
            out[-1] += " " + ln.strip()
    return out


def watch(home: Path, state: Path) -> list[str]:
    """What has changed since the last look, written into the daily log. The first look only learns what is there. Raises OSError where the file is there and can't be
    read: that no rule can be seen doesn't mean that none holds."""
    held, back = (points(t) for t in (split((home / FILE).read_text(encoding="utf-8-sig", errors="replace")) if (home / FILE).exists() else ("", "")))
    with store.changing(state / "standing.json", {}) as was:
        known, was["rules"] = was.get("rules"), held
    if known is None:
        return []
    said = [f"a rule of Operator's was written into {FILE.as_posix()}: {r}" for r in held if r not in known]
    said += [f"a rule of Operator's {'was taken back' if any(r in b or b in r for b in back) else f'no longer stands in {FILE.as_posix()}'}: {r}" for r in known if r not in held]
    for s in said:
        daylog.append("body", s)
    return said


def rows(path: Path) -> list[dict]:
    """For the index: each rule by itself. One that was taken back stands there twice, as it was given and as it was taken back, each on its day: whoever looks
    at a day between the two finds that it held."""
    held, back = split(path.read_text(encoding="utf-8-sig", errors="replace"))
    out, days = [], lambda t: re.findall(r"\b\d{4}-\d\d-\d\d\b", t)

    def add(kind: str, text: str, day: str, settles: list[str]) -> str:
        out.append({"ref": f"{FILE.as_posix()}#{len(out)}", "day": day, "time": "", "kind": kind, "text": text, "settles": settles})
        return out[-1]["ref"]
    for r in points(held):
        add("rule", f"Rule of Operator's: {r}", (days(r) or [""])[0], [])
    for r in points(back):
        m = _WHEN.search(r)
        was = r[:m.start()] if m and m.start() else r
        given = (days(was) or [""])[0]
        ended = m[1] if m and m[1] else next((d for d in reversed(days(r)) if d != given), "")
        add("rule taken back", f"Rule of Operator's that was taken back: {r}", ended or given, [add("rule", f"Rule of Operator's: {was}", given, [])] if ended and was != r else [])
    return out
