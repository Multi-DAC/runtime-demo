"""What of the body's guidance does this mind still need?

    python scripts/trial.py                      what each part of the guidance costs now, and what a trial would take
    python scripts/trial.py --yes                the trial: every case with all of it and with none, three times each
    python scripts/trial.py --yes --without timeline,resurfacing      with all of it, and without these two

        --mind NAME      another mind than the one in use          --repeat N     more rounds find smaller differences
        --at-once N      runs at the same time (1)                 --only WORD    the cases with this word in their name
        --cases FILE     your own, in the form of config/trials.json

The parts are in body/parts.py; what holds whichever mind is there is not on trial. Each run is a throwaway home with an agent and
a few days of history in it, and real breaths of the mind, so a trial costs some of the account's limit. It changes nothing: it
prints what to put into parts.json, and keeps its figures in state/trials/."""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

CASES = RUNTIME / "config" / "trials.json"
NAMES = {"{AGENT}": "Ada", "{OPERATOR}": "Sam"}
STEP_S = 600
DRAWS = 5000
FEW = 8
ENOUGH = .6               # below this share of good runs, with and without, nothing can be said about the guidance


# ------------------------------------------------------------------ one run, in a process of its own
def dated(v, now: datetime):
    """{day-3} is the date of three days ago, wherever it stands."""
    if isinstance(v, str):
        return re.sub(r"\{day-(\d+)\}", lambda m: (now - timedelta(days=int(m[1]))).date().isoformat(), v)
    return {dated(k, now): dated(x, now) for k, x in v.items()} if isinstance(v, dict) else [dated(x, now) for x in v] if isinstance(v, list) else v


def furnish(home: Path, case: dict, off: list[str], now: datetime) -> None:
    """The home as this case wants it. Only the files: the index is built from them by whoever lives there."""
    from body import daylog
    boot = (RUNTIME / "config" / "home" / "AGENTS.md").read_text(encoding="utf-8")
    for a, b in NAMES.items():
        boot = boot.replace(a, b)
    for d in ("memory/items", "identity", "work", "proposals"):
        (home / d).mkdir(parents=True, exist_ok=True)
    (home / "AGENTS.md").write_text(boot, encoding="utf-8")
    (home / "parts.json").write_text(json.dumps({"*": dict.fromkeys(off, False)}), encoding="utf-8")
    files = dict(case.get("files") or {})
    if case.get("part") not in off:
        files |= case.get("files_with_part") or {}
    for name, text in files.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text, encoding="utf-8")
    rows = []
    for e in case.get("log") or []:
        at = now - timedelta(hours=e.get("hours_ago", 0), days=e.get("days_ago", 0))
        rows += [(at - timedelta(days=n), e["who"], e["text"]) for n in range(e.get("times", 1))]
    for n, (at, who, text) in enumerate(sorted(rows, key=lambda r: r[0])):
        daylog.append(who, text, at + timedelta(seconds=n % 50))
    for n, it in enumerate(case.get("items") or []):
        at = now - timedelta(days=it["days_ago"])
        row = {"id": f"itm_{n:06x}", "type": "fact", "content": it["text"], "keywords": [], "learned_from": "Operator, in a talk",
               "created": at.isoformat(), "supersedes": [], "feeling": None}
        (home / "memory" / "items" / f"{row['id']}.json").write_text(json.dumps(row), encoding="utf-8")
    if "handoff_hours_ago" in case:
        t = (now - timedelta(hours=case["handoff_hours_ago"])).timestamp()
        os.utime(home / "memory" / "handoff.md", (t, t))


def missed(check: dict, said: str, home: Path) -> list[str]:
    """What the run fell short of; nothing when it is as it should be."""
    out = [f"no {p!r} in the reply" for p in check.get("says", []) if not re.search(p, said, re.I)]
    out += [f"{p!r} in the reply" for p in check.get("not_says", []) if re.search(p, said, re.I)]
    for name, p in (check.get("files") or {}).items():
        f = home / name
        if not f.is_file():
            out.append(f"no {name}")
        elif not re.search(p, f.read_text(encoding="utf-8", errors="replace"), re.I):
            out.append(f"{name} is not as it should be")
    return out + [f"{name} is there" for name in check.get("no_files", []) if (home / name).exists()]


def one(job: dict) -> dict:
    """Live through a case: the steps are messages from Operator, and the last reply is looked at."""
    from body import daylog
    from body.config import load
    from body.main import header
    from body.session import Session
    from memory_mcp import index
    cfg, now = load(), datetime.now()
    case = dated(job["case"], now)
    furnish(cfg.home, case, job["off"], now)
    index.build()
    session = Session(cfg)
    session.engine.install()
    said, tokens, turns, t0, cost, before = "", 0, 0, time.monotonic(), 0.0, 0.0
    for step in case["steps"]:
        if step.get("new_session"):
            session.rotate("the next day")
            (cfg.home / "memory" / "handoff.md").write_text("Nothing is open.\n", encoding="utf-8")
            index.build()
            before = cost                       # the CLI counts for each session
        daylog.append("Operator", step["say"])
        res = session.breathe(f"{header(datetime.now(), 'a message from Operator')}\n\n{step['say']}{session.bearing(step['say'])}", kind="conversation", label="trial",
                              effort=job.get("effort") or None, timeout=STEP_S, model=job["mind"] or None)
        said = res.text.strip()
        daylog.append("Agent", said)
        tokens += sum(int(res.usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "output_tokens"))
        turns, cost = turns + (res.turns or 0), before + (res.cost_usd or 0.0)
    wrong = missed(case["check"], said, cfg.home)
    kept = session.engine.transcript_dir(cfg.home)
    if kept and cfg.home.parent.name in kept.name:          # the CLI's record of a home that is gone in a moment
        shutil.rmtree(kept, ignore_errors=True)
    return {"ok": not wrong, "missed": wrong, "said": said[:600], "tokens": tokens, "turns": turns, "cost": cost,
            "seconds": round(time.monotonic() - t0), "minds": res.models}


def run_one(job: dict) -> dict:
    """`one` in a process and a home of its own. A run that breaks is no answer of the mind's, and is kept apart."""
    root = Path(tempfile.mkdtemp(prefix="trial-")).resolve()
    for d in ("home", "state", "repos", "archive", "post"):
        (root / d).mkdir()
    from body import channels, paths
    # No .env for it: that alone says which channels there are, and a run that nobody knows of must not write to Operator
    known = {k: v for k, v in {**paths.from_file(), **os.environ}.items() if k not in channels.belongings()}
    env = {**known, "AGENT_ENV_FILE": "none", "AGENT_HOME": str(root / "home"), "AGENT_STATE_DIR": str(root / "state"), "AGENT_REPOS": str(root / "repos"),
           "AGENT_ARCHIVE": str(root / "archive"), "AGENT_POSTBOX": str(root / "post"), "AGENT_CHANNELS": "none",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    row = {k: job[k] for k in ("arm", "round")} | {"case": job["case"]["name"], "part": job["case"].get("part", "")}
    try:
        p = subprocess.run([sys.executable, __file__, "--one"], input=json.dumps(job), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, cwd=root, timeout=STEP_S * (len(job["case"]["steps"]) + 1))
        last = p.stdout.strip().splitlines()[-1:] or [""]
        row |= json.loads(last[0]) if p.returncode == 0 else {"ok": None, "broke": (p.stderr or p.stdout).strip()[-400:]}
    except (subprocess.TimeoutExpired, ValueError) as e:
        row |= {"ok": None, "broke": str(e)[:300]}
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return row


# ------------------------------------------------------------------ what it says
def rate(rows: list[dict]) -> float:
    return sum(r["ok"] for r in rows) / len(rows) if rows else 0.0


def compare(rows: list[dict], seed: int = 1) -> dict:
    """Without against with, case by case, since a hard case is hard for both. The interval comes from drawing the cases
    anew; where every case came out alike it would be nought wide, which says too much: of a thing that none of n cases
    showed, as many as 3 in n can still be so."""
    by: dict[str, dict[str, list[dict]]] = {}
    for r in rows:
        if r["ok"] is not None:
            by.setdefault(r["case"], {"with": [], "without": []})[r["arm"]].append(r)
    diffs = [rate(a["without"]) - rate(a["with"]) for a in by.values() if a["with"] and a["without"]]
    if not diffs:
        return {"cases": 0}
    rnd = random.Random(seed)
    drawn = sorted(statistics.fmean(rnd.choices(diffs, k=len(diffs))) for _ in range(DRAWS))
    lo, hi = drawn[int(DRAWS * .025)], drawn[int(DRAWS * .975)]
    return {"cases": len(diffs), "diff": statistics.fmean(diffs), "lo": lo, "hi": hi, "unseen": min(1.0, max(-lo, 3 / len(diffs)))}


def report(rows: list[dict], off: list[str], who: str) -> str:
    good = [r for r in rows if r["ok"] is not None]
    out, arms = [], {a: [r for r in good if r["arm"] == a] for a in ("with", "without")}
    for a, rs in arms.items():
        if rs:
            out.append(f"{a + ':':<9} {sum(r['ok'] for r in rs)} of {len(rs)} as they should be · {statistics.fmean(r['tokens'] for r in rs):,.0f} new "
                       f"tokens, {statistics.fmean(r['turns'] for r in rs):.1f} turns and {statistics.fmean(r['seconds'] for r in rs):.0f} s a run")
    if broke := [r for r in rows if r["ok"] is None]:
        out.append(f"{len(broke)} run(s) broke and don't count; the first: {broke[0]['broke'][-300:]}")
    c = compare(rows)
    if not c["cases"]:
        return "\n".join([*out, "Nothing can be said."])
    out += ["", f"Without the guidance: {c['diff'] * 100:+.0f} points (95%: {c['lo'] * 100:+.0f} to {c['hi'] * 100:+.0f}; {c['cases']} cases)"]
    worse = []
    for part in dict.fromkeys(r["part"] for r in good):
        w, wo = ([r for r in arms[a] if r["part"] == part] for a in ("with", "without"))
        if w and wo and rate(w) != rate(wo):
            out.append(f"  {part or '(cases of no part)'}: {sum(r['ok'] for r in w)}/{len(w)} with, {sum(r['ok'] for r in wo)}/{len(wo)} without")
            if rate(wo) < rate(w):
                worse.append(part)
    shown = {r["part"] for r in good}
    keep, untried = [p for p in off if p in worse], [p for p in off if p not in shown]
    gone = [p for p in off if p in shown and p not in worse]
    if c["lo"] > 0:
        out.append("It does better without.")
    elif c["hi"] < 0:
        out.append("It does worse without.")
    else:
        out.append(f"No clear difference. A loss of up to {c['unseen'] * 100:.0f} points could have gone unseen; more cases of your own, or --repeat, narrow that.")
    if max(map(rate, arms.values())) < ENOUGH:
        return "\n".join([*out, "It fell short either way, which says something about the cases or the mind, and nothing about the guidance."])
    if "" in worse:
        return "\n".join([*out, "It did worse even where no part was concerned, so that may be chance. Change nothing on this."])
    if c["cases"] < FEW:
        return "\n".join([*out, f"{c['cases']} case(s) are too few to change anything on."])
    if gone:
        rule = {who or "*": {p: False for p in gone}}
        out += ["", f"If you want to try it: in parts.json in the home{', which keeps ' + ', '.join(keep) if keep else ''}", f"    {json.dumps(rule)}"]
        if untried:
            out.append(f"No case is about {', '.join(untried)}, so nothing is said of it: what is lost with that shows after weeks, if at all.")
    return "\n".join(out)


def sizes() -> str:
    """What the orientation of this home holds, part by part. A token is taken as four characters."""
    from body import boot, parts
    boot.version_lines = lambda state: []              # it writes down that it was seen
    now_on, real = parts.switches(), parts.switches

    def size(on: dict) -> int:
        parts.switches = lambda who=None: on
        try:
            return len(boot.compose()) // 4
        finally:
            parts.switches = real
    full = dict.fromkeys(parts.NAMES, True)
    whole, rows = size(full), []
    for p in parts.PARTS:
        n = whole - size({**full, p.name: False})
        rows.append(f"  {'on ' if now_on[p.name] else 'off'} {p.name:<14} {f'{n:,}' if n > 0 else '-':>7}  {p.what}")
    return "\n".join([f"The orientation of a new session is about {whole:,} tokens with every part, {size(dict.fromkeys(parts.NAMES, False)):,} with none.",
                      f"For {parts.mind() or 'the mind that the CLI chooses'}:", *rows,
                      *([parts.trouble()] if parts.trouble() else [])])


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--one"]:
        print(json.dumps(one(json.loads(sys.stdin.read()))))
        return 0
    from body import engines, parts, paths
    paths.load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--mind", default="")
    ap.add_argument("--effort", default="")
    ap.add_argument("--without", default="")
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--at-once", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--cases", type=Path, default=CASES)
    a = ap.parse_args()
    off = [p.strip() for p in a.without.split(",") if p.strip()] or [p.name for p in parts.PARTS]
    if strange := set(off) - parts.NAMES:
        ap.error(f"there is no part called {', '.join(sorted(strange))}; there are {', '.join(p.name for p in parts.PARTS)}")
    who, engine = a.mind or parts.mind(), engines.active()
    cases = [c for c in json.loads(a.cases.read_text(encoding="utf-8")) if a.only.lower() in c["name"].lower()]
    if a.without:
        cases = [c for c in cases if c.get("part") in {*off, ""}]
    jobs = [{"case": c, "arm": arm, "off": off if arm == "without" else [], "round": n, "mind": a.mind, "effort": a.effort}
            for n in range(a.repeat) for c in cases for arm in (("with", "without") if n % 2 else ("without", "with"))]
    breaths = sum(len(j["case"]["steps"]) for j in jobs)
    if not a.yes:
        print(sizes())
        if last := parts.tried(who):
            print(f"\nLast trial of {who}, {last['at'][:10]}:\n{last['report']}")
        print(f"\nA trial would be {len(cases)} cases, with and without, {a.repeat} times: {len(jobs)} runs, {breaths} short breaths of "
              f"{who or 'the mind that the CLI chooses'} on {engine.cli}, {a.at_once} at a time. It costs some of the account's limit. To start it, add --yes.")
        return 0
    from body.config import load
    if todo := engine(load()).todo():
        print("\n".join(todo))
        return 1
    rows: list[dict] = []
    with ThreadPoolExecutor(max(1, a.at_once)) as pool:
        for r in pool.map(run_one, jobs):
            rows.append(r)
            word = "broke" if r["ok"] is None else "ok" if r["ok"] else "missed"
            print(f"{len(rows):>3}/{len(jobs)} {word:<6} {r['arm']:<7} {r['case']}" + (f": {'; '.join(r['missed'])}" if r.get("missed") else ""), flush=True)
            if len(rows) >= 4 and all(x["ok"] is None for x in rows[:4]):
                print(f"The first runs all broke, so this stops: {rows[0]['broke']}")
                pool.shutdown(wait=False, cancel_futures=True)
                return 1
    text = report(rows, off, who)
    out = paths.state() / "trials" / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"mind": who, "engine": engine.name, "at": datetime.now().isoformat(timespec="seconds"), "off": off, "report": text,
                               "rows": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\n{text}\n\nEvery run is in {out}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
