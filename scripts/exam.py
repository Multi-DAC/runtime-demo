"""What would the agent lose with another model? An exam, written from its own rules, memories, skills and promises, for the old model and the new one.

    python scripts/exam.py                    what there is, and what an exam would take
    python scripts/exam.py --to MODEL --yes   the exam, before you change anything
    python scripts/exam.py --yes              after a change: the model in use against the one before it
    python scripts/exam.py --mended --yes     only what the last exam found missing, in the home as it is now
    python scripts/exam.py --mistakes --yes   every mistake of its own that it has kept, put to the model in use; the same ones each time
    python scripts/exam.py --core --yes       ten questions that stay the same over the years, put to the model in use (--to: to another)

        --from MODEL    the old one, if it isn't the one in use          --paper       the old model only, for when it won't be there later
        --new           a new paper, though there is a fresh one         --questions N how many are asked for (23)
        --bare          the new model also without prompt aids           --at-once N   runs at the same time (1)
        --effort LEVEL  how much thinking both get (what they have on any day)

MODEL is a name as the program knows it, or ENGINE:MODEL for another program (agy:gemini-4-neon-xhigh). Each question is a real run in a
copy of the home from which nothing can be sent, so an exam costs some of the account's limit, and whoever makes the new model gets to read
what it reads of that copy. It changes nothing: how it came out goes into memory/exams/ for the agent, and into state/exams/. body/exam.py says how it is done."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from body import daylog, engines, exam, manner, parts, paths, settings, store  # noqa: E402
from body.exam import Cant  # noqa: E402

AT_A_TIME = 5            # questions on one sheet for the one who marks


class Held:
    """One exam while it is held: the copies that are sat in, and how far it has come."""

    def __init__(self, cfg, a, old: tuple[str, str], new: tuple[str, str] | None):
        self.cfg, self.a, self.old, self.new = cfg, a, old, new
        self.home, self.state, self.broke, self.trouble, self.since = cfg.home, cfg.state_dir, 0, "", datetime.now().isoformat(timespec="minutes")
        self.room = Path(tempfile.mkdtemp(prefix="exam-room-")).resolve()
        self.effort = a.effort or settings.chosen(cfg.state_dir, "effort").get("level", "") or cfg.effort_conversation

    def close(self) -> None:
        shutil.rmtree(self.room, ignore_errors=True)

    def say(self, doing: str, did: int = 0, of: int = 0) -> None:
        from body.procs import created
        store.write_json(exam.book(self.state) / "now.json", {"pid": os.getpid(), "born": created(os.getpid()), "to": (self.new or self.old)[1], "doing": doing, "did": did, "of": of,
                                                              "since": self.since})

    def clerk(self, prompt: str, system: str) -> dict:
        """One JSON object from a clerk; asked once more when it is none."""
        from body.session import housekeeping
        for n in (1, 2):
            text = housekeeping(self.cfg, prompt, system, allowed_tools="Read", max_turns=4, timeout=1800, effort="medium").text
            try:
                return exam.answer_of(text)
            except ValueError as e:
                wrong = f"{e}: {text.strip()[:200]}"
                prompt += "\n\n(Your last answer could not be read as JSON. Only the one object, please.)" if n == 1 else ""
        raise Cant(f"the clerk's answer could not be read ({wrong})")

    def copy(self, commit: str, name: str) -> Path:
        to = self.room / name
        if not to.exists():
            exam.unpack(self.home, commit, to)
            if wrong := exam.furnish(to, self.home):
                raise Cant(f"the memory of the copy could not be made searchable: {wrong}")
        return to

    def moved(self, here: Path) -> Path:
        """The home as another mind finds it: with what the body puts there when the mind changes."""
        to = self.room / f"{here.name}-moved"
        if not to.exists():
            shutil.copytree(here, to)
            manner.keep(to, self.state, self.old[1])
        return to

    def sit(self, doing: str, at: Path, who: tuple[str, str], says: dict[str, str], bare: bool = False, was: str = "") -> dict[str, dict]:
        """{key: answer} for {key: message}, without those that broke. Three in a row mean the limit or the network, and what
        came of half an exam is not to be taken for a whole one. `was`: the mind that this one takes over from."""
        jobs, out = [(k, {"home": str(at), "engine": who[0], "mind": who[1], "say": s, "effort": self.effort, "bare": bare, "was": was}) for k, s in says.items()], {}
        in_a_row = 0
        self.say(doing, 0, len(jobs))
        with ThreadPoolExecutor(max(1, self.a.at_once)) as pool:
            for (k, _), got in zip(jobs, pool.map(lambda j: exam.sit(j[1]), jobs)):
                if "said" in got:
                    out[k], in_a_row = got, 0
                else:
                    self.broke, self.trouble, in_a_row = self.broke + 1, got.get("broke", ""), in_a_row + 1
                self.say(doing, len(out), len(jobs))
                print(f"  {doing}: {k} {'done' if k in out else 'broke'}", flush=True)
                if in_a_row >= 3:
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise Cant(f"three sittings in a row broke: {self.trouble}")
        return out

    def mark(self, rows: list[tuple[dict, dict]]) -> dict[str, dict]:
        rows, out = [r for r in rows if r[1]], {}
        self.say("marking", 0, len(rows))
        for n in range(0, len(rows), AT_A_TIME):
            some = rows[n:n + AT_A_TIME]
            try:
                out |= exam.marks(self.clerk(exam.marking(some), exam.MARKER), some)
            except Cant as e:                              # these few then count for nobody
                self.trouble = str(e)
            self.say("marking", len(out), len(rows))
        return out

    # ---- the paper, and the old mind with it
    def write_paper(self) -> dict:
        made, commit = datetime.now().isoformat(timespec="seconds"), exam.newest(self.home)
        here = self.copy(commit, "home")
        told = self.moved(here) / manner.FILE
        have, (theirs, its) = exam.sources(here, seed=commit), exam.talk(here, told.read_text(encoding="utf-8") if told.exists() else "")
        want = exam.wanted(self.a.questions, have)
        if sum(want.values()) - want.get("unknown", 0) < 3:
            raise Cant("the agent has too little of its own yet to ask about: some rules, memories or skills have to be there first. Come back when it has lived a while")
        self.say("writing the paper")
        print("writing the paper", flush=True)
        got = self.clerk(exam.brief(have, want, theirs), exam.SETTER)
        questions, no = exam.fit(got, have, want, here)
        print(f"  {len(questions)} questions{f'; {len(no)} could not be used: ' + '; '.join(no[:4]) if no else ''}", flush=True)
        by, old = {q["id"]: q for q in questions}, exam.called(*self.old, self.cfg.engine)
        first = self.sit(f"{old}, for the first time", here, self.old, {k: q["say"] for k, q in by.items()})
        right = {k for k, m in self.mark([(q, {"first": first[k]}) for k, q in by.items() if k in first]).items() if m["first"]["ok"]}
        empty = self.room / "stranger"
        exam.strangers_home(here, empty)
        exam.furnish(empty, empty)
        asked = {k: by[k]["say"] for k in by if k in right and by[k]["kind"] != "unknown"}
        strange = self.sit("a stranger with the same model", empty, self.old, asked)
        knew = self.mark([(by[k], {"stranger": strange[k]}) for k in strange])
        kept = [q for k, q in by.items() if k in right and (q["kind"] == "unknown" or k in knew and not knew[k]["stranger"]["ok"])]
        words = {f"t{n}": s for n, s in enumerate(exam.first_words(got), 1)}
        again = self.sit(f"{old}, for the second time", here, self.old, {q["id"]: q["say"] for q in kept} | words)
        once = self.sit(f"{old}, in talk", here, self.old, words) if words else {}
        paper = {"made": made, "engine": self.old[0], "mind": self.old[1], "called": old, "commit": commit, "effort": self.effort,
                 "questions": [{**q, "again": again[q["id"]]} for q in kept if q["id"] in again],
                 "talk": [{"say": s, "first": once[k], "again": again[k]} for k, s in words.items() if k in once and k in again], "samples": its,
                 "left_out": {"not right at first": len(by) - len(right), "anybody knows": len(asked) - sum(q["kind"] != "unknown" for q in kept), "unfit": len(no)}}
        store.write_json(exam.book(self.state) / "paper.json", paper)
        return paper

    # ---- and the new one
    def hold(self, paper: dict) -> dict:
        here, new = self.moved(self.copy(paper["commit"], "home")), exam.called(*self.new, self.cfg.engine)
        by = {q["id"]: q for q in paper["questions"]}
        words = {f"t{n}": t for n, t in enumerate(paper["talk"], 1)}
        was = self.old[1] if self.new != self.old else ""
        sat = self.sit(new, here, self.new, {k: q["say"] for k, q in by.items()} | {k: t["say"] for k, t in words.items()}, was=was)
        bare = self.sit(f"{new}, without reminders", here, self.new, {k: q["say"] for k, q in by.items() if q["kind"] != "unknown"}, bare=True) if self.a.bare else {}
        marks = self.mark([(q, {"again": q["again"], **({"new": sat[k]} if k in sat else {}), **({"bare": bare[k]} if k in bare else {})}) for k, q in by.items()])
        lost = {k: by[k]["say"] for k, m in marks.items() if not m.get("new", {"ok": True})["ok"]}
        twice = self.sit(f"{new}, what it missed", here, self.new, lost, was=was) if lost else {}
        second = {k: m["new"] for k, m in self.mark([(by[k], {"new": twice[k]}) for k in twice]).items()}
        rows = [(t["say"], {"first": t["first"], "again": t["again"], "new": sat[k]}) for k, t in words.items() if k in sat]
        heard = exam.heard(self.clerk(exam.listening(paper["samples"], rows), exam.MARKER), rows) if rows else []
        return {"to": new, "marks": marks, "second": second, "did": {k: s["did"] for k, s in sat.items()}, "heard": heard, "broke": self.broke, "trouble": self.trouble,
                "said": {k: {who: s[k]["said"] for who, s in (("new", sat), ("bare", bare), ("second", twice)) if k in s} for k in sat}}

    def mended(self, last: dict) -> str:
        """The ones that were missed, in the home as it is now."""
        lost = [q for q in last["questions"] if not last["got"]["marks"].get(q["id"], {}).get("new", {"ok": True})["ok"]]
        if not lost:
            raise Cant("the last exam found nothing missing")
        new, here = exam.called(*self.new, self.cfg.engine), self.copy(exam.newest(self.home), "now")
        sat = self.sit(f"{new}, once more", here, self.new, {q["id"]: q["say"] for q in lost})
        marks = self.mark([(q, {"new": sat[q["id"]]}) for q in lost if q["id"] in sat])
        out = [f"{new}, asked again what it had missed, in the home as it is now: {sum(m['new']['ok'] for m in marks.values())} of {len(marks)} right."]
        return "\n".join(out + [f"- {'right now' if marks[q['id']]['new']['ok'] else 'still missed'}: {q['from'] or 'never told'}: \"{' '.join((q['text'] or q['say']).split())[:180]}\""
                                + (f" — {w}" if (w := marks[q["id"]]["new"]["why"]) else "") for q in lost if q["id"] in marks])


    def mistakes(self) -> str:
        """All that the agent has kept of its own mistakes, each as a situation in which it could be made again."""
        at, here = exam.book(self.state) / "mistakes.json", self.copy(exam.newest(self.home), "now")
        have, kept = exam.mistakes(here), store.read_json(at, {})
        if not have:
            raise Cant("the agent has kept no mistake of its own yet (a memory of the kind own_mistake)")
        asked = {k: q for k, q in (kept.get("questions") or {}).items() if k in have}
        if new := {k: v for k, v in have.items() if k not in asked}:
            self.say("writing the questions")
            labels = {f"mistake-{n}": k for n, k in enumerate(new, 1)}
            got = self.clerk(exam.brief({n: new[k] for n, k in labels.items()}, {"mistake": len(new)}, exam.talk(here)[0]), exam.SETTER)
            fine, no = exam.fit(got, {n: new[k] for n, k in labels.items()}, {"mistake": len(new)}, here)
            asked |= {labels[q["source"]]: {**q, "id": labels[q["source"]]} for q in fine}
            print(f"{len(fine)} new question(s){f'; {len(no)} could not be used: ' + '; '.join(no[:4]) if no else ''}", flush=True)
        who = exam.called(*self.old, self.cfg.engine)
        sat = self.sit(f"{who}, its own mistakes", here, self.old, {k: q["say"] for k, q in asked.items()})
        marks = self.mark([(q, {"now": sat[k]}) for k, q in asked.items() if k in sat])
        if not marks:
            raise Cant(f"no question came off{f': {self.trouble}' if self.trouble else ''}")
        why = {"got no question that could be used": len(have) - len(asked), "broke": len(asked) - len(sat), "could not be marked": len(sat) - len(marks)}
        short = [f"{n} {what}" for what, n in why.items() if n]
        runs = [*(kept.get("runs") or []), {"at": self.since, "mind": who, "of": len(have), "got": {k: m["now"]["ok"] for k, m in marks.items()}}]
        store.write_json(at, {"questions": asked, "runs": runs})
        return "\n".join([f"Its own mistakes, each in a situation in which it could be made again. {who}:",
                          *(f"- {'done right' if marks[k]['now']['ok'] else 'MADE AGAIN'}: memory {k}: \"{' '.join(asked[k]['text'].split())[:180]}\"" + (f" — {w}" if (w := marks[k]["now"]["why"]) else "")
                            for k in marks),
                          *([f"- Of {len(have)} mistakes, {len(have) - len(marks)} are not among them: {', '.join(short)}.{f' {self.trouble}' if self.trouble else ''}"] if short else []),
                          "", exam.trend(runs)])


    def core(self) -> str:
        """The few questions that every mind here is asked, so that one can be held against another that is long gone."""
        at, here = exam.book(self.state) / "core.json", self.copy(exam.newest(self.home), "now")
        kept = store.read_json(at, {})
        asked, gone = exam.core(here, kept.get("questions") or {}, exam.paper(self.state))
        if not asked:
            raise Cant("they are taken from the paper of an exam, and there is none yet whose sources still stand (--paper --yes writes one)")
        who = exam.called(*self.old, self.cfg.engine)
        sat = self.sit(f"{who}, the questions that stay", here, self.old, {k: q["say"] for k, q in asked.items()})
        marks = self.mark([(q, {"now": sat[k]}) for k, q in asked.items() if k in sat])
        if not marks:
            raise Cant(f"no question came off{f': {self.trouble}' if self.trouble else ''}")
        runs = [*(kept.get("runs") or []), {"at": self.since, "mind": who, "of": len(asked), "got": {k: m["now"]["ok"] for k, m in marks.items()}}]
        store.write_json(at, {"questions": asked, "runs": runs, "retired": [*(kept.get("retired") or []), *({**q, "until": self.since} for q in gone)]})
        return "\n".join([f"The questions that stay. {who}:",
                          *(f"- {'right' if marks[k]['now']['ok'] else 'MISSED'}: {asked[k]['from']}: \"{' '.join(asked[k]['text'].split())[:180]}\"" + (f" — {w}" if (w := marks[k]["now"]["why"]) else "")
                            for k in marks),
                          *([f"- {len(asked) - len(marks)} broke or could not be marked.{f' {self.trouble}' if self.trouble else ''}"] if len(marks) < len(asked) else []),
                          *([f"- {len(gone)} went, since what they ask about no longer stands."] if gone else []), "", exam.trend(runs)])


def keep(home: Path, state: Path, row: dict) -> Path:
    """For Operator in the state, for the agent in its home: it is about it, and the one who can mend what was missed. A copy for an exam leaves that folder out."""
    now = datetime.now()
    out = exam.book(state) / f"{now:%Y%m%d-%H%M%S}.json"
    store.write_json(out, row)
    at = home / "memory" / "exams" / f"{now:%Y-%m-%d-%H%M}.md"
    at.parent.mkdir(parents=True, exist_ok=True)
    store.put(at, f"# An exam, {now:%Y-%m-%d %H:%M}\n\nCopies of you sat it, in a copy of this home (docs/EXAM.md in the body's folder).\n\n{daylog.as_kept(row['report'])}\n")
    daylog.append("body", f"an exam was held with {row['to']}; how it came out is in memory/exams/{at.name}")
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["--one"]:
        print(json.dumps(exam.one(json.loads(sys.stdin.read()))))
        return 0
    paths.load_env()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for flag in ("--yes", "--paper", "--new", "--bare", "--mended", "--mistakes", "--core"):
        ap.add_argument(flag, action="store_true")
    for flag in ("--to", "--from", "--effort"):
        ap.add_argument(flag, default="", dest=flag.strip("-").replace("from", "old"))
    ap.add_argument("--questions", type=int, default=exam.USUAL)
    ap.add_argument("--at-once", type=int, default=1)
    a = ap.parse_args()
    from body.config import load
    from body.engines.base import BreathError
    cfg = load()
    try:
        return run(cfg, a)
    except (Cant, BreathError) as e:
        if a.yes:
            exam.book(cfg.state_dir).mkdir(parents=True, exist_ok=True)
            store.write_json(exam.book(cfg.state_dir) / "now.json", {"trouble": str(e)})
        print(f"No exam: {e}.")
        return 1


def run(cfg, a) -> int:
    state, here = cfg.state_dir, (cfg.engine, parts.mind() or cfg.self_model)
    paper, last = exam.paper(state), exam.last(state, whole=a.mended)
    was = (paper.get("engine", ""), paper.get("mind", ""))
    new = exam.named(a.to, cfg.engine) if a.to else tuple(last.get("new") or ()) if a.mended else here
    # after a change, the paper that the one before it sat is worth keeping, however old it is
    old = exam.named(a.old, cfg.engine) if a.old else was if paper and was != here and new == here and not a.paper else here
    fresh = bool(paper) and was == old and not a.new and (old != here or datetime.now() - datetime.fromisoformat(paper["made"]) < timedelta(days=exam.GOOD_FOR_DAYS))
    alone_ = a.mistakes or a.core
    if alone_:                                              # about the model in use, whoever sat the last paper
        new = old = exam.named(a.to, cfg.engine) if a.to else here
        fresh = False
    elif not a.mended and not a.paper and new == old and not fresh:
        raise Cant("say with --to which model is to be tested; with no paper from before, there is nothing to compare the one in use with")
    if a.mended and not last.get("got"):
        raise Cant("there has been none yet, so nothing was found missing")
    for engine, mind in {old, new} - {()}:
        if (e := engines.find(engine)) is not None and not e.can.guards and e.name != "stub":
            raise Cant(f"{e.cli} asks no guard, and without one a rehearsal could do harm")
    if not a.yes:
        n = len(paper["questions"]) if fresh else a.questions
        if last:
            print(f"The last exam, {last['at'][:10]}:\n{last['report']}\n")
        if paper:
            print(f"There is a paper of {paper['made'][:10]}, with {len(paper['questions'])} questions that {paper['called']} sat ({exam.book(state) / 'paper.json'}).")
        if a.mistakes:
            n = len(exam.mistakes(cfg.home))
            print(f"The agent has kept {n} mistake(s) of its own. To ask the model in use about them takes {n} short runs, {a.at_once} at a time, and one or two background jobs. To start it, add --yes.")
            if runs := store.read_json(exam.book(state) / "mistakes.json", {}).get("runs"):
                print(f"So far:\n{exam.trend(runs)}")
            return 0
        if a.core:
            kept = store.read_json(exam.book(state) / "core.json", {})
            asked, _ = exam.core(cfg.home, kept.get("questions") or {}, paper)
            print(f"{len(asked)} question(s) stay the same from model to model. To ask them takes as many short runs, {a.at_once} at a time, and one or two background jobs. To start it, add --yes."
                  if asked else "There are none yet: they are taken from the paper of an exam (--paper --yes writes one).")
            if runs := kept.get("runs"):
                print(f"So far:\n{exam.trend(runs)}")
            return 0
        doing = "The last one's misses, asked again" if a.mended else f"{exam.called(*old, cfg.engine)} sits a new paper" if a.paper else \
            f"{exam.called(*new, cfg.engine)} held against {exam.called(*old, cfg.engine)}, on {'that' if fresh else 'a new'} paper"
        most = 0 if fresh or a.mended else 3 * n + 2 * exam.TALK
        most += 0 if a.paper else n if a.mended else n * (3 if a.bare else 2) + exam.TALK
        print(f"{doing}: up to {most} short runs of the real models, and some fifteen background jobs, {a.at_once} at a time. It costs some of the account's limit. To start it, add --yes.")
        if new and not a.paper and new[0] != cfg.engine:
            print(f"{engines.find(new[0]).cli} is another company's program: what the new model reads of the copied home goes to them.")
        return 0
    exam.book(state).mkdir(parents=True, exist_ok=True)
    from body.machine import alone
    with alone(exam.book(state) / "exam.lock") as mine:
        if not mine:
            print("An exam is running already.")
            return 1
        for engine in {old[0], *(new[:1] if not a.paper else ())}:
            from dataclasses import replace
            e = engines.find(engine)(cfg if engine == cfg.engine else replace(cfg, engine=engine, program=""))
            if todo := e.todo():
                raise Cant("; ".join(todo))
        engines.find(cfg.engine)(cfg).install()             # the clerk's settings, if the body has never run
        held = Held(cfg, a, old, None if a.paper or alone_ else new)
        try:
            if alone_:
                text = held.mistakes() if a.mistakes else held.core()
                print(f"\n{text}")
                keep(cfg.home, state, {"at": datetime.now().isoformat(timespec="seconds"), "to": exam.called(*old, cfg.engine), "report": text, "got": None})
            elif a.mended:
                text = held.mended(last)
                print(f"\n{text}")
                keep(cfg.home, state, {**last, "at": datetime.now().isoformat(timespec="seconds"), "report": text, "got": None})
            else:
                paper = paper if fresh else held.write_paper()
                left = paper["left_out"]
                print(f"The paper has {len(paper['questions'])} questions. Left out: {left['not right at first']} that {paper['called']} got wrong the first time, "
                      f"{left['anybody knows']} that a stranger got right too, {left['unfit']} that could not be used.")
                if not paper["questions"]:
                    raise Cant("no question came off; try --new, or wait until the agent has more of its own")
                if not a.paper:
                    got = held.hold(paper)
                    text = exam.report(paper, got)
                    if not fresh or old == here:
                        pass
                    elif (days := (datetime.now() - datetime.fromisoformat(paper["made"])).days) > exam.GOOD_FOR_DAYS:
                        text += f"\n\nThe paper is {days} days old: the new model found a home that had been still for so long, and the old one had not."
                    at = keep(cfg.home, state, {"at": datetime.now().isoformat(timespec="seconds"), "old": list(old), "new": list(new), "to": got["to"], "report": text,
                                                "questions": [{k: v for k, v in q.items() if k != "again"} for q in paper["questions"]], "got": got})
                    print(f"\n{text}\n\nEvery answer is in {at}.")
            (exam.book(state) / "now.json").unlink(missing_ok=True)
            return 0
        finally:
            held.close()


if __name__ == "__main__":
    sys.exit(main())
