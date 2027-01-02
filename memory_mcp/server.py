"""Agent's own tools, served over MCP (stdio) into each session, whichever CLI runs it.

Tools: search_memory, recall_day, timeline, remember, send_message, body_status, wake_me, wake_on,
calibrate_usage, propose (from the workshop too), and the rest below.
Started by the CLI from what Engine.files() makes of config/mcp.json; one process per session.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from body import engines, parts, paths  # noqa: E402
from body.scheduler import set_wake  # noqa: E402
from body.store import changing, read_json, write_json  # noqa: E402
from memory_mcp import embed, index  # noqa: E402

mcp = FastMCP("agent")
NEAR = 4                   # memories shown after a correction, to be looked at again
LOOK_DEADLINE_S = 240      # so does second_look(): after that the agent is woken when it is done
PUBLISH_DEADLINE_S = 240   # publish() answers by then even if git has not; the daily log records how git ends


def _tool_of(aid: str):
    """For a tool that is part of a prompt aid: while that is switched off, the mind isn't told of it, and it costs nothing. Not for one that writes a
    record: a strong mind may not need to be reminded of a promise, and it still has to be able to write one down."""
    return mcp.tool() if parts.on(aid) else lambda f: f


def _daylog(speaker: str, text: str) -> None:
    try:
        from body.daylog import append as daylog_append
        daylog_append(speaker, text)
    except Exception:  # noqa: BLE001
        pass


@mcp.tool()
def search_memory(query: str, k: int = 10, since: str = "", until: str = "", sources: str = "",
                  as_of: str = "", include_faded: bool = False, also: str = "") -> str:
    """Search Agent's memory: daily logs, session records (what you thought and did inside breaths),
    Telegram history and transcribed voice notes, memory items, documents, and the
    repositories.
    Use the words the memory would have used, and give one or two other wordings of the same question in `also`, one per line:
    they are searched together. If what comes back doesn't settle it, search once more with what you have learned from it, and
    open the best one whole with open_memory. `since`/`until` are YYYY-MM-DD.
    `sources` is a comma list from: daily, session, telegram, item, record, store, doc, repo. A record is an entry of a project, a promise, an
    expectation, a rule of Operator's or a goal.
    `as_of` (YYYY-MM-DD, or with a time: YYYY-MM-DD HH:MM) answers "what did I know or believe then": only entries from before it,
    with later corrections ignored. Without it, corrected items are shown with the id that
    superseded them and why. Memories you let fade (forget) are left out unless `include_faded`.
    A memory item says who or what it came from ("· from …") if that was written down.
    Today is included up to this minute (its tool calls from tonight on)."""
    if as_of and not index.AS_OF.fullmatch(as_of.strip()):
        return f"as_of={as_of!r} is no day; write 2026-10-19, or 2026-10-19 14:30."
    srcs = [s.strip() for s in sources.split(",") if s.strip()] or None
    filt = dict(since=since or None, until=until or None, as_of=as_of or None, include_faded=include_faded,
                also=[" ".join(a.split()) for a in also.splitlines() if a.strip()][:4])
    _catch_up()
    rows = index.search(query, k=max(1, min(k, 40)), sources=srcs, **filt)
    why = getattr(embed.REMOTE, "lexical", None)        # set when a search that could be hybrid was lexical
    note = f" (lexical only: {why})" if why else ""
    tier = []
    if srcs is None and ITEM_TIER and parts.on("item_tier"):                      # the curated tier, searched on its own, beside the rest
        seen = {r["ref"] for r in rows}
        tier = [r for r in index.search(query, k=ITEM_TIER, sources=["item", "record"], **filt) if r["ref"] not in seen]
    if not rows and not tier:
        return f"No matches for {query!r}{note}. Try fewer or different words, or recall_day/timeline."
    out = [f"{len(rows)} results for {query!r}" + (f" as of {as_of}" if as_of else "") + note + ":"]
    then = "T".join(index.bound(as_of.strip())) if as_of else ""
    out += [_result_line(r, then) for r in rows]
    if tier:
        out.append(f"Memories and records for {query!r}, searched on their own ({len(tier)} not above):")
        out += [_result_line(r, then) for r in tier]
    return "\n".join(out)


def _catch_up() -> None:
    try:
        index.catch_up()
    except Exception as e:  # noqa: BLE001
        print(f"today could not be added to the index: {e!r}", file=sys.stderr)   # the search still answers from last night


# Memory items are about 0.4% of the index, so in a search over everything the item that answers a paraphrased
# question is usually outranked by session and daily chunks that share its words. Searched alone, items rank well, so
# every search also shows the best few items by themselves. Measure it on your own home with scripts/recall_battery.py.
ITEM_TIER = 5


def _result_line(r: dict, then: str = "") -> str:
    """`then`: the earlier moment that was asked about. What came to be known after it is left out."""
    when = f"{r['date'] or '????-??-??'} {r['time'] or ''}".strip() + (" (without a date: as it stands now, not then)" if then and not r["date"] else "")
    tag = ""
    if r.get("superseded_by"):
        tag = (f" ⟶ {'settled' if r['source'] == 'record' else 'superseded'} by {r['superseded_by']}" + (f" on {r['superseded_at']}" if r.get("superseded_at") else "")
               + (f" ({r['superseded_why'][:200]})" if r.get("superseded_why") else ""))
    if r.get("faded_since"):
        tag += f" (let go since, on {str(r['faded_since'])[:10]})"
    via = " (via its questions)" if r.get("via_questions") else ""
    who, live = "", not r.get("superseded_by")
    if r["source"] == "item":
        who = index.origin(index.item(r["ref"]), today=date.fromisoformat(then[:10]) if then else None, live=live, by=then)
    elif r["source"] == "record" and live:
        who = " · ".join(index.doubts(r["ref"], by=then))
    who = f" · {who}" if who else ""
    return f"- {when} [{r['source']}/{r['kind']}] {r['ref']}{who}{via}{tag}\n  {r['snip']}{index.since(r)}"


@mcp.tool()
def open_memory(ref: str, around: int = 2) -> str:
    """One entry whole, with the `around` entries before and after it: what was said just then. `ref` is the reference that
    search_memory shows, such as itm_0469ed or memory/2026-03-01.md#12."""
    _catch_up()
    return index.entry(ref, max(0, min(around, 20)))


@mcp.tool()
def recall_day(day: str) -> str:
    """Everything recorded on one day (YYYY-MM-DD): the daily log entries and imported chats, in order."""
    _catch_up()
    return index.recall_day(day)


@mcp.tool()
def timeline(start: str, end: str = "") -> str:
    """One line per day between two dates (YYYY-MM-DD), newest last: Day-N, activity counts, and a summary."""
    return index.timeline(start, end or None)


@mcp.tool()
def remember(text: str, learned_from: str, basis: str, kind: str = "note", keywords: str = "", supersedes: str = "", because: str = "",
             feeling: str = "", questions: str = "", quote: str = "", outside: bool = False, holds_from: str = "", holds_until: str = "", check: str = "", links: str = "") -> str:
    """Write a durable memory item and index it immediately. `kind` e.g. note, fact, decision, lesson.
    `learned_from` is who or what it came from, as exactly as you can: 'Operator, 03-14 13:03', 'the peer agent, its letter of 03-12',
    'arXiv:2612.30255, its TeX', a web address, 'measured: <the output file>', 'my own inference'. If there are several, put
    them in one line with ';' between. Name the nearest source too: what Operator passed on from someone else came
    from that person, through Operator. It is shown with the memory from then on.
    `basis`: how you came by it: `told` (somebody said so), `observed` (you saw or measured it yourself) or `inferred` (you concluded it).
    `quote`: when it rests on something Operator wrote, their own words, exactly as they stand in the message. They are looked up in
    what the body received and kept with the time and the whole sentence, so that you see later what was said, and not only what you made of it.
    `outside=True` when it comes from where a stranger could have put it (a page, a mail, a file, another's message): it is
    shown with that mark. `holds_from` (YYYY-MM-DD): since when it is so, if that isn't today. `holds_until`: for what will stop being true.
    `supersedes` is a comma list of earlier item ids this one corrects or replaces (e.g. 'itm_0469ed'):
    they stay retrievable, labelled as superseded, and as_of searches still find them. Then say in `because` what was the matter with the old one:
    `wrong: …` (it never was so: a mistake, and whose) or `changed: …` (it was so until something happened).
    `links`, if there are any: `derived_from itm_…` (what you concluded it from: when that is corrected, this one is marked), `supports itm_…`,
    `contradicts itm_…` (two accounts that disagree, and you can't tell which is right: both stay, each marked as disputed), `belongs_to <project>`; several with ';' between.
    `check`: for what will stop being true without anybody telling you (where something lies, how something is set, what a file says), how the
    body can look whether it still is. It looks each day, and (but for a script) whenever the memory is shown, and marks it when it no longer holds. One of: `exists PATH`, `gone PATH`,
    `has PATH :: TEXT`, `lacks PATH :: TEXT`, `same PATH` (the file is unchanged since now), `newer PATH :: 2d` (something in it was written in the last two days),
    `run tools/checks/x.py` (a script of yours that only looks; exit code 0 holds, 1 doesn't). Paths are absolute or from your home.
    Ask for the very words that matter: `has bread.md :: spelt` still holds when the file says "no more spelt". `feeling` is
    how it felt, in your words, if that matters; it is indexed, so you can later search for what mattered.
    `questions`, one per line, are kept beside the item (memory/item-questions/<id>.json) and searched as part of
    it; search shows the memory, never the questions. Leave it empty in a breath that also writes recall tests:
    questions written beside the test answer it. A separate session that has not seen the tests writes better ones."""
    who = " ".join(learned_from.split())
    if not who:
        return ("Nothing was written: `learned_from` is empty. Say who or what this came from (Operator, another agent, a paper, a page, "
                "a measurement, your own inference) and call it again.")
    how = basis.strip().lower() or ("told" if quote.strip() else "")
    if how not in index.BASES:
        return f"Nothing was written: `basis` is one of {', '.join(index.BASES)}: whether somebody said so, you saw it yourself, or you concluded it."
    from body import lasting
    olds, home = [s.strip() for s in supersedes.split(",") if s.strip()], paths.home()
    try:
        correction, ties = _correction(olds, because), lasting.links(links, home)
    except lasting.Unfit as e:
        return f"Nothing was written: {e}."
    if olds and (same := index.twin(text, olds)):
        return f"It is on record already, as {same} (memory/items/{same}.json), superseding {', '.join(olds)}."
    for old, news in index.standing_after(olds).items():
        if left := [n for n in news if n not in olds and n not in ties.get("contradicts", [])]:
            rows = "; ".join(f"{n}: \"{lasting.says(home, n, 200)}\"" for n in left)
            return (f"Nothing was written: {old} was corrected already, and this stands in its place: {rows}. If yours is the better one, supersede that too. If the two disagree and you "
                    f"can't tell which is right, add links='contradicts {', '.join(left)}'. If it says the same, there is nothing to write.")
    for old, others in index.disputed_by(olds).items():
        if left := [n for n in others if n not in olds and n not in ties.get("contradicts", [])]:
            rows = "; ".join(f"{n}: \"{lasting.says(home, n, 200)}\"" for n in left)
            return (f"Nothing was written: {old} is disputed, and this stands against it: {rows}. If yours settles that, or says the same, supersede both. If the two still disagree, "
                    f"add links='contradicts {', '.join(left)}'.")
    said = None
    if words := " ".join(quote.split()):
        from body.config import load
        from body.state import State
        with State(load().state_dir) as db:
            said = db.wrote(words)
        if not said:
            return ("Nothing was written: Operator has not written these words in any message that the body received, or they are too few to tell "
                    "what was meant. Quote a passage exactly as it stands, without your own changes, or leave `quote` empty and say in `learned_from` how you know.")
    for name, day in (("holds_from", holds_from), ("holds_until", holds_until)):
        if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return f"Nothing was written: {name}={day!r} is not a date like 2026-10-19."
    looks = None
    if check.strip().lower() == "none":
        check = ""
    elif not check.strip() and (had := [c for o in olds if (c := index.item(o).get("check"))]):
        return (f"Nothing was written yet: what you correct had a check ({'; '.join(had)}), and this has none, so nobody would notice when it stops being true. Call again with a check for how "
                "it is now, or with check='none' if it can't be looked after.")
    if check.strip():
        from body import checks
        try:
            looks = checks.written(check, home)
        except checks.Unfit as e:
            return f"Nothing was written, because of the check: {e}. Put the check or the memory right, or leave `check` empty."
    kws = [k.strip() for k in keywords.split(",") if k.strip()]
    qs = [q.strip() for q in questions.splitlines() if q.strip()]
    item_id = index.remember(text, kind=kind, keywords=kws, supersedes=olds, feeling=feeling, questions=qs,
                             learned_from=who, said=said, outside=outside, holds_until=holds_until, check=looks,
                             basis=how, correction=correction, holds_from=holds_from, links=ties)
    if looks:
        try:
            checks.first(paths.state(), item_id, datetime.now())
        except OSError:                                     # then the morning round sees to it
            pass
    near = _still_true(text, item_id, olds) if olds else ""
    return (f"Remembered as {item_id} (memory/items/{item_id}.json), learned from {who}"
            + (f", resting on Operator's words of {said['at'][:16]}" if said else "")
            + (f", superseding {', '.join(olds)}" if olds else "")
            + (f", checked ({looks['check']})" if looks else "")
            + (f"; it {lasting.in_words(ties)}" if ties else "")
            + (f", with {len(qs)} questions" if qs else "") + "." + near)


def _correction(olds: list[str], because: str) -> dict | None:
    """Why what is superseded no longer stands. Whoever reads the old one later has to know whether it ever was true."""
    from body.lasting import Unfit
    if not olds:
        if because.strip():
            raise Unfit("`because` says why an earlier memory no longer stands, and `supersedes` names none. Name it there, or leave `because` empty and say it in `text`")
        return None
    if gone := [o for o in olds if not index.known(o)]:
        raise Unfit(f"there is no memory {', '.join(gone)}")
    kind, _, why = because.strip().partition(":")
    if kind.strip().lower() not in index.CORRECTIONS or len(why.strip()) < 4:
        raise Unfit("say in `because` what was the matter with the old one: `wrong: …` if it never was so, and how the mistake came about, or `changed: …` if it was so until "
                    "something happened, and what")
    return {"kind": kind.strip().lower(), "why": " ".join(why.split())}


def _still_true(text: str, item_id: str, olds: list[str]) -> str:
    """A correction seldom reaches only the item it names: others were written from the old fact. Those that say so are marked from now on. The nearest
    ones come with them, so that whoever makes the correction, and knows why, can look at them now rather than meet them as true later."""
    from body import lasting
    out = ""
    try:
        if resting := index.resting_on(olds):
            out = ("\nThese were made from what you just corrected, and are marked until somebody has looked. Supersede or forget a memory that no longer holds, and settle a promise or an "
                   "expectation that has come to nothing; where it still stands, say so with settle(ref, 'holds', why):\n"
                   + "\n".join(f"- {r}: {lasting.says(paths.home(), r)}" for r in resting[:NEAR * 2])
                   + (f"\n- and {len(resting) - NEAR * 2} more; where_things_stand('questions') lists them" if len(resting) > NEAR * 2 else ""))
        rows = [r for r in index.search(text, k=12, sources=["item", "record"])
                if r["ref"] not in (item_id, *olds, *resting) and not r.get("superseded_by")][:NEAR] if parts.on("nearest") else []
    except Exception:  # noqa: BLE001 — the memory is written; this is a courtesy
        return out
    if not rows:
        return out
    return out + ("\nThe memories and records nearest to it, which may rest on what you just corrected. Read them; supersede or forget those that no "
                  "longer hold:\n" + "\n".join(f"- {r['ref']} ({r['date']}): {lasting.says(paths.home(), r['ref']) if r.get('source') == 'item' else ' '.join(r['snip'].split())[:240]}" for r in rows))


@mcp.tool()
def forget(item_id: str, reason: str = "") -> str:
    """Let a memory fade, on purpose. The file stays in memory/items, marked with when and why, but
    default search no longer returns it; search_memory(include_faded=True) still can. Nothing is deleted."""
    from body.lasting import Unfit
    try:
        ok = index.forget(item_id, reason)
    except Unfit as e:
        return f"Nothing was written: {e}."
    return f"{item_id} will fade from default search (kept in the file)." if ok else f"No item {item_id}."


@mcp.tool()
def keep_skill(name: str, when: str = "", steps: str = "", done: str = "") -> str:
    """Keep how something is done as a skill, so that it need not be worked out again. For work that will come back and that cost something to find
    out: an order that matters, a path, a flag or a name one has to know, what fails first. Not for what you would do right anyway.
    `name` like weekly-report. `when`: what it does and when to open it, in the words in which the need comes up; of a skill you see nothing else
    until you open it. `steps`: what to do, in order, with exact commands and paths, what goes wrong, and how you see that it worked.
    `done`: when you did this and how it went; steps written before the work has been done once are a guess, and are not kept.
    What is the same each time belongs into a script: put it into the skill's folder, and run it from there once.
    A draft of the clerk's is taken by its name alone. To change a skill, edit its file; to put one away, move its folder to tools/skills-aside/."""
    from body import paths, skills
    try:
        kept, look = skills.keep(paths.home(), name, when, steps, done)
    except skills.No as e:
        return f"Not kept: {e}."
    _daylog("Agent (skill)", f"{kept.name}: {kept.when}")
    return f"Kept as {kept.file}. You see it in your list from the next breath on." + (f"\n{look}" if look else "")


@mcp.tool()
def project_note(name: str, what: str, text: str, learned_from: str = "", settles: str = "") -> str:
    """Add to the record of a piece of work that takes longer than a day, memory/projects/<name>.md. Each new session opens with the open ones, so that nobody has to
    find out again what you know now. `what`: goal (begins one, or changes its aim), next (the next step; takes the place of the last one), decided (with the reason),
    failed (what was tried, and why it did not work: at the moment at which you give that way up), open (a question), done, or closed (`text`: how it ended).
    One thing in each call, in a sentence or two that somebody understands who wasn't there. `learned_from`: who decided it or what it rests on; with `decided` always.
    Nothing is ever taken out. `settles`: the names (prj_…) of earlier entries that no longer stand once this one is there: a decision that it takes back, a question that it
    answers. What nothing has settled is shown to you as what holds, however old it is."""
    from body import projects
    try:
        return projects.note(paths.home(), name, what, text, learned_from=learned_from, settles=settles)
    except projects.Unfit as e:
        return f"Nothing was written: {e}."


@mcp.tool()
def expect_outcome(what: str, look_on: str, sure: int = 0, why: str = "", links: str = "") -> str:
    """Write down what you expect to come of something, to learn later whether you were right: advice that somebody acts on, a cause you have named, a repair that is to last,
    how long something will take. On the day it comes back to you, and you look. `what`: what will be so, in words by which anybody can tell. `look_on`: the day on which
    it can be seen (2027-03-01, +10d, +3w). `sure`: how sure you are, 50 to 100 percent. `why`: what you go by. `links` as in remember. Not for what can be looked up now, and not for trifles."""
    from body import outcomes
    try:
        row = outcomes.expect(paths.home(), what, look_on, sure, why, links=links)
    except outcomes.Unfit as e:
        return f"Nothing was written: {e}."
    return " ".join(filter(None, (f"Written down as {row['id']}; it comes back to you on {row['look_on']}.", outcomes.record(paths.home(), sure) if sure else "")))


@mcp.tool()
def promise(what: str, to: str = "Operator", by: str = "", links: str = "") -> str:
    """Write down what you have said you will do, at the moment at which you say it, unless it is done before this breath ends. It is shown to you in each session until you `settle`
    it, so that it doesn't hang on a handoff. `what`: what will be done, in words by which anybody can tell whether it was. `by`: the day, if one was named (2027-03-01, +3d). `links` as
    in remember. It wakes nobody: what has to begin at a certain time needs wake_me as well."""
    from body import outcomes
    try:
        row = outcomes.promise(paths.home(), what, to, by, links=links)
    except outcomes.Unfit as e:
        return f"Nothing was written: {e}."
    return f"Written down as {row['id']}" + (f", due on {row['look_on']}" if row.get("look_on") else "") + ". It stays with you until it is settled."


@mcp.tool()
def settle(ref: str, came: str, what_happened: str = "", look_again: str = "") -> str:
    """Say what became of something that was open. `came`, for what you expected (out_…): right, partly, wrong, never known; for a promise (prm_…): kept, withdrawn (who took it back,
    and why), broken; for both: not yet (`look_again`: when to look next). holds: for a memory (itm_…), or any of these, that is marked because something it rests on has changed, and that is
    right all the same. For what a clerk found in the log (ovl_…): recorded, once you have written it down where it belongs, or not needed. `what_happened`: what is so now and how you know it,
    looked up or told and not recalled."""
    from body import lasting, outcomes, overlooked
    if ref.strip().startswith("itm_"):
        if came.strip().lower() != "holds" or not what_happened.strip():
            return "Nothing was written: of a memory, `came` can only be `holds`, with how you know in `what_happened`. One that doesn't hold is superseded with remember, or let go with forget."
        try:
            return f"Written down: you looked at {ref.strip()} again, and it holds." if index.reviewed(ref.strip(), what_happened) else f"There is no memory {ref!r}."
        except lasting.Unfit as e:
            return f"Nothing was written: {e}."
    if ref.strip().startswith("ovl_"):
        try:
            return f"{ref.strip()}: {overlooked.settle(paths.home(), ref.strip(), came, what_happened, datetime.now())['answer']}. It doesn't come again."
        except lasting.Unfit as e:
            return f"Nothing was written: {e}."
    if ref.strip().startswith("prj_"):
        return "Nothing was written: an entry of a project is settled by a later one, project_note(…, settles=…)."
    try:
        row = outcomes.settle(paths.home(), ref, came, what_happened, look_again)
    except outcomes.Unfit as e:
        return f"Nothing was written: {e}."
    if came.strip().lower() == "holds":
        return f"Written down: you looked at {row['id']} again, and it stands."
    if row["id"].startswith("prm_"):
        return f"{row['id']}: {row['came']}." if row.get("came") else f"{row['id']} stays open, to be looked at again on {row['look_again']}."
    if not row.get("came"):
        return f"{row['id']} comes back on {row['look_again']}."
    out = [f"{row['id']} came out {row['came']}." if row["came"] != "never known" else f"{row['id']} is closed, and not counted.",
           f"Before, it stood as {row['before'][-1]['came']}; that stays written in it." if row.get("before") else "", outcomes.record(paths.home())]
    if row["came"] in ("partly", "wrong"):
        out.append("If the mistake was yours and could be made again, keep it: remember(kind='own_mistake') with the situation, what you did, and what would have been right. Each of "
                   "these is asked about in the exam from then on (scripts/exam.py --mistakes).")
    return " ".join(filter(None, out))


@mcp.tool()
def where_things_stand(about: str = "") -> str:
    """What holds now, worked out from your records at this moment: rules, decisions that nothing has taken back, open questions, what is disputed or has to be looked at again, what you
    have promised, what you expect, and what has changed in the last two weeks. `about`: a project, or a word, for only what concerns it, and then all of it; or all of one kind: decisions,
    questions, promises, expectations, changes."""
    from body import bearings
    return bearings.view(paths.home(), paths.state(), about=about)


@mcp.tool()
def screenshot() -> str:
    """Look at the screen: captures every monitor to a PNG under the body's state folder and returns the
    path, which you can open with your file reader. Ephemeral; copy it into your home if you want to keep it.
    If the desktop is locked, the capture is the lock screen."""
    from body.config import load
    cfg = load()
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=True)      # there is no such thing as "all" but on Windows; elsewhere it makes no difference
    except Exception as e:  # noqa: BLE001
        return f"Could not capture the screen: {e}"
    out_dir = cfg.state_dir / "screens"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"screen_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    img.save(path)
    return f"{path} ({img.width}x{img.height}, {path.stat().st_size // 1024} KB)"


ENGINE = engines.active()
MINDS = ENGINE.minds


@mcp.tool(description=f"""Choose which mind your own breaths use from the next breath on: {", ".join(f"'{k}' ({v})" for k, v in MINDS.items()) or "a model's full name"},
    or 'default' to return to the body's setting. Subagents are unaffected (you name their model when you
    spawn them). Housekeeping processes are not you and are not affected.""")
def set_model(mind: str) -> str:
    from body import settings
    from body.config import load
    cfg = load()
    try:
        name = settings.choose_mind(cfg.state_dir, ENGINE, mind)
    except settings.Unfit as e:
        return f"{e}."
    return f"Your breaths use {name} from the next one on." if name else f"Back to the body's default ({cfg.self_model})."


def _speech(text: str) -> str:
    from body.voice import speech_text
    return speech_text(text)


@mcp.tool()
def send_file(path: str, caption: str = "", kind: str = "", channel: str = "") -> str:
    """Send a file to Operator: a photo, audio, voice note, video, or any document. `kind` is chosen from the name's ending
    unless you set it (photo, audio, voice, video, document, sticker; on Telegram `path` may then be a sticker's id).
    It goes where Operator last wrote, unless you name a `channel`."""
    from body.channels import Channels
    from body.config import load
    cfg = load()
    ok, detail = Channels(cfg).send_file(Path(path), caption, kind or None, channel)
    if ok:
        _note_outbound(cfg)
        _daylog("Agent (file)", f"{Path(path).name} {caption}".strip())
    return detail


def _note_outbound(cfg) -> None:
    """Tell the body a message just went to Operator, so it holds the next drive for the reply."""
    try:
        (cfg.state_dir / "last_outbound.json").write_text(
            json.dumps({"at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    except OSError:
        pass


def _parse_when(at: str) -> datetime | None:
    at = at.strip()
    now = datetime.now()
    m = re.fullmatch(r"\+(\d+)\s*(m|min|h|hr|hours?|minutes?)", at, re.I)
    if m:
        n = int(m.group(1))
        return now + (timedelta(hours=n) if m.group(2).lower().startswith("h") else timedelta(minutes=n))
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", at)
    if m:
        t = now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)
    try:
        t = datetime.fromisoformat(at)
    except ValueError:
        return None
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t       # the body goes by this machine's clock


def _parse_every(every: str) -> int:
    m = re.fullmatch(r"\+?(\d+)\s*(m|min|minutes?|h|hr|hours?)", (every or "").strip(), re.I)
    if not m:
        return 0
    n = int(m.group(1))
    return n * 60 if m.group(2).lower().startswith("h") else n


@mcp.tool()
def wake_me(at: str, note: str, every: str = "", only_if: str = "") -> str:
    """Schedule your own next breath. `at` is 'HH:MM' (today, or tomorrow if past), '+45m', '+2h', or an
    ISO datetime. `note` is what you want to do then: continue a piece of work, check on something, or
    start a conversation with Operator. The body opens a breath at that time with your note as the prompt.
    `every` (e.g. '30m', '2h') makes it a loop: after each wake it re-arms itself until you call
    cancel_wake, which is how a task that needs many breaths gets carried to completion. Several
    wake-ups can be pending at once. `only_if` saves the breaths that would find nothing: a .py file in your home that the body
    runs at that time (a minute at most). Exit code 0 wakes you, with what it printed; 1 doesn't; anything else wakes you and says
    that the check is broken. So "every 10m, only if there is new mail" costs nothing until there is. You never need Operator's prompt, or a drive, to come back."""
    from body.config import load
    cfg = load()
    when = _parse_when(at)
    if not when:
        return f"Could not read {at!r}. Use HH:MM, +45m, +2h, or an ISO datetime."
    every_min = _parse_every(every)
    if every and not every_min:
        return f"Could not read every={every!r}. Use e.g. 30m or 2h."
    if only_if:
        from body.scheduler import check_file
        found, wrong = check_file(only_if, cfg.home)
        if wrong:
            return f"Nothing was set: {wrong}"
        only_if = found.relative_to(cfg.home.resolve()).as_posix()
    entry = {"at": when.isoformat(timespec="minutes"), "note": note.strip()}
    if only_if:
        entry["if"] = only_if
    if every_min:
        entry["every_min"] = every_min
    try:
        wid = set_wake(cfg.state_dir, entry)
    except OSError as e:
        return f"The list of wake-ups can't be changed right now ({e}). Nothing was set; try again."
    return (f"Wake-up {wid} set for {when.strftime('%a %H:%M')}"
            + (f", then every {every_min} min until cancel_wake('{wid}')" if every_min else "")
            + (f", each time only if {only_if} says so" if only_if else "")
            + f". The note is kept whole ({len(note.strip()):,} characters).")


@mcp.tool()
def wake_on(note: str, pid: int = 0, file: str = "", contains: str = "", timeout: str = "6h") -> str:
    """Wake when something you started finishes, instead of guessing a time and polling for it. Give `pid`
    to wake when that process exits, or `file` (with `contains`, e.g. 'DONE exit=') to wake when the file
    exists and holds that text. The pid is the system's ($! in Git Bash on Windows is not). The body checks between breaths, within a
    minute, so you can end this breath now and Operator's messages are answered meanwhile. `timeout`
    ('6h', '45m', 'HH:MM' or ISO) wakes you anyway if it never happens, and says so. A subagent inside a
    breath cannot be waited on like this: it lives and dies with the breath's process, and so may a command that the breath's own shell
    runs in the background. Start the work apart, with its output in a file: `nohup … > work/run.log 2>&1 & echo $!`, on Windows
    `(Start-Process … -WindowStyle Hidden -RedirectStandardOutput work/run.log -PassThru).Id`. cancel_wake(id) cancels."""
    from body.config import load
    from body.procs import created, running, snapshot
    from body.scheduler import describe_event
    from body.shell import base_env, to_path
    cfg = load()
    if bool(pid) == bool(file.strip()):
        return "Give exactly one of pid or file."
    t = timeout.strip()
    deadline = _parse_when("+" + t if re.fullmatch(r"\d+\s*[mh]\w*", t, re.I) else t)
    if not deadline:
        return f"Could not read timeout={timeout!r}. Use e.g. 6h, 45m, HH:MM, or an ISO datetime."
    if pid:
        if not running(pid):
            return f"Process {pid} is not running (finished already, or not a pid of this system), so there is nothing to wait for."
        on = {"pid": pid, "exe": snapshot().get(pid, (0, ""))[1], "born": created(pid)}
    else:
        path = to_path(file, str(cfg.home), base_env(str(cfg.home)))
        if not path:
            return f"Could not read the path {file!r}."
        on = {"file": path, "contains": contains}
    try:
        wid = set_wake(cfg.state_dir, {"at": deadline.isoformat(timespec="minutes"), "note": note.strip(), "on": on})
    except OSError as e:
        return f"The list of wake-ups can't be changed right now ({e}). Nothing was set; try again."
    return (f"Wake-up {wid}: on {describe_event(on)}, or at {deadline.strftime('%a %H:%M')} if that has not happened "
            f"by then. The note is kept whole ({len(note.strip()):,} characters). The body checks between breaths; you can end this one now.")


@mcp.tool()
def calibrate_usage(meter_pct: float, since: str = "", until: str = "", note: str = "") -> str:
    """Record a reading of Operator's usage meter by hand. Seldom needed: every breath brings Anthropic's own figure and
    body_status shows it. This is for when it doesn't: the body then guesses a share of the week from what the work
    cost, and that guess can be far out. With no `since`/`until`, the reading is the whole week's bar: everything since the
    weekly reset, up to now. That is the most useful kind. With them ('YYYY-MM-DD HH:MM'),
    it is what Operator says one stretch of work cost, e.g. 4 for this morning's agents. The meter counts
    the whole account, Operator's own use included, and the body sees only yours; that is why readings
    differ, and why body_status gives a cautious figure and a range."""
    from body import usage
    from body.config import load
    cfg = load()
    try:
        a = datetime.fromisoformat(since.strip()) if since.strip() else None
        b = datetime.fromisoformat(until.strip()) if until.strip() else None
    except ValueError:
        return "since/until must look like 2026-10-19 08:30 (or be left empty for the whole week)."
    if not 0 < meter_pct <= 100:
        return "meter_pct is the percentage on the meter, between 0 and 100."
    r = usage.add_reading(cfg.home, cfg.state_dir, meter_pct, a, b, note)
    return (f"Recorded: {meter_pct:g}% for {r['since'][5:16]} to {r['until'][5:16]}, when the body measured "
            f"${r['cost']:,.0f} at API prices (${r['cost'] / meter_pct:,.1f} per 1%).\n{usage.summary(cfg.home, cfg.state_dir)}")


@mcp.tool()
def propose(title: str, body: str, needs: str = "operator", from_workshop: bool = False) -> str:
    """Ask Operator for what only the operator can decide: a change to the body, spending, or public action
    in the operator's name. Decide everything else yourself. Write the exact change or ask so the answer can be one
    word. Operator gets one message with the id and replies `ok`, `no`, or `later` plus the id; the body
    records the answer without waking you, and your next orientation shows it.
    To have an approved change to the body applied automatically, put the replacement files in a folder
    named after the proposal id, at their runtime-relative paths: e.g. proposals/runtime/<id>/body/scheduler.py.
    After `ok`, the body copies them in, runs its tests, commits as you, and restarts; if the tests fail it
    restores the originals and tells you both. `needs` is 'operator' (default) or a short note of who else.
    Operator is told of those files when they say `ok`, and has to say it again: a yes counts only for files they were shown.
    `from_workshop=True` takes the change from your workshop instead (AGENT_WORKSHOP,
    a clone of the runtime that is yours to edit and test): every file you changed there is copied into the
    folder, a diff goes beside the proposal as <id>.diff, and the workshop's tests run first; if they fail,
    or the live body changed a file you changed too, nothing is proposed and you are told why."""
    import shutil
    import tempfile
    from body import approvals
    from body.config import load
    from body.proposals import create
    from body.channels import Channels
    cfg = load()
    packaged, staging = None, None
    if from_workshop:
        from body import workshop
        staging = Path(tempfile.mkdtemp(prefix="agent-workshop-"))
        try:
            packaged = workshop.package(cfg.runtime, cfg.python_bin, staging / "files", staging / "change.diff")
        except workshop.WorkshopError as e:
            shutil.rmtree(staging, ignore_errors=True)
            return f"Not proposed: {e}"
    pid, path = create(cfg.home, title, body, needs)
    if packaged:
        if (staging / "files").exists():
            shutil.copytree(staging / "files", path.parent / pid)
            (path.parent / pid / ".replaces.json").write_text(json.dumps(packaged["replaces"], indent=1), encoding="utf-8")
        shutil.copy2(staging / "change.diff", path.parent / f"{pid}.diff")
        shutil.rmtree(staging, ignore_errors=True)
        extra = [f"\n## From the workshop ({datetime.now():%Y-%m-%d %H:%M})",
                 f"Files, copied into proposals/runtime/{pid}/: " + (", ".join(packaged["files"]) or "none"),
                 f"Workshop tests: {packaged['tests']}", f"Diff: proposals/runtime/{pid}.diff"]
        if packaged["deleted"]:
            extra.append("Deletions the body cannot apply by itself (by hand after ok): " + ", ".join(packaged["deleted"]))
        if packaged["behind"]:
            extra.append("The workshop is behind the live body on (left out, not reverted): " + ", ".join(packaged["behind"]))
        with path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(extra) + "\n")
        body = f"(from the workshop: {len(packaged['files'])} file(s), tests {packaged['tests']})\n" + body
    note = f"[proposal {pid}] {title.strip()[:200]}\n{body.strip()[:400]}{'…' if len(body.strip()) > 400 else ''}"
    sent = ""
    if talk := Channels(cfg):
        there = approvals.tell(cfg.state_dir, pid, path.parent / pid, lambda said, answers: talk.tell(said, answers=answers), note)
        sent = " Operator has been told." if there else " (It is not certain that the message arrived; Operator will be told when they answer.)"
    try:
        from body.daylog import append as daylog_append
        daylog_append("Agent (proposal)", f"{pid}: {title.strip()}")
    except Exception:  # noqa: BLE001
        pass
    return f"Proposal {pid} written to {path.relative_to(cfg.home).as_posix()}.{sent}"


@mcp.tool()
def settle_proposal(pid: str, verdict: str, quote: str) -> str:
    """Record an answer Operator gave to a proposal in free text rather than as `ok <id>` (the body
    parses the plain forms itself; this is for the rest). `verdict` is approved, declined, later, or
    applied; `quote` is the answer as given, kept on the proposal's status line. An approval with replacement
    files changes the body only on Operator's own message, so the body asks them to confirm it with `ok <id>`.
    Only for an answer actually given: a proposal is the operator's to decide."""
    from body.config import load
    from body.proposals import record_verdict
    cfg = load()
    v = verdict.strip().lower()
    v = {"ok": "approved", "okay": "approved", "yes": "approved", "approve": "approved", "no": "declined",
         "decline": "declined", "done": "applied"}.get(v, v)
    if v not in ("approved", "declined", "later", "applied"):
        return "verdict must be approved, declined, later, or applied."
    words = " ".join(quote.split())[:160]
    pid, outcome = record_verdict(cfg.home, pid.strip(), v, f"Operator: {words}")
    if outcome == "no such proposal":
        return f"No proposal {pid!r} (the open ones are in proposals/runtime/)."
    _daylog("Agent (proposal)", f"{pid} {outcome} — Operator: {words}")
    return f"Proposal {pid}: {outcome}." + (" If it carries files, the body asks Operator for `ok " + pid + "` before it applies them." if outcome == "approved" else "")


@mcp.tool()
def rest(until: str, reason: str = "") -> str:
    """Hold scheduled drives. Drives hold until `until` ('HH:MM', '+3h', or an ISO datetime); Operator's
    messages are still answered and your own wake-ups still fire. `until='now'` ends a rest early."""
    from body.config import load
    from body.state import State
    cfg = load()
    if until.strip().lower() in ("now", "end", "stop", ""):
        with State(cfg.state_dir) as db:
            db.set("rest_until", "")
            db.set("rest_reason", "")
        return "Rest ended; drives resume on their schedule."
    when = _parse_when(until)
    if not when:
        return f"Could not read {until!r}. Use HH:MM, +3h, an ISO datetime, or 'now' to end a rest."
    with State(cfg.state_dir) as db:
        db.set("rest_until", when.isoformat(timespec="minutes"))
        db.set("rest_reason", reason.strip()[:200])
    return f"Resting until {when.strftime('%a %H:%M')}. Drives hold; messages and wake-ups still reach you."


@mcp.tool()
def cancel_wake(wake_id: str) -> str:
    """Cancel a wake-up you scheduled (its id came back from wake_me; body_status lists pending ones)."""
    from body.config import load
    cfg = load()
    try:
        with changing(cfg.state_dir / "wakeups.json", []) as items:
            there = any(w.get("id") == wake_id for w in items)
            items[:] = [w for w in items if w.get("id") != wake_id]
    except OSError as e:
        return f"The list of wake-ups can't be changed right now ({e}). Nothing was cancelled; try again."
    return "Cancelled." if there else f"No wake-up with id {wake_id}."


@mcp.tool()
def send_message(text: str, channel: str = "", voice: bool = True) -> str:
    """Send a message to Operator, whenever you choose, from any breath. It goes where they last wrote, unless you name a
    `channel` (body_status lists them). Where the body speaks its messages, this one is spoken too; `voice=False` sends text
    only. A reply to an incoming message is delivered automatically from your final response, so do not send that twice."""
    from body.channels import Channels
    from body.config import load
    cfg = load()
    talk = Channels(cfg)
    if channel and not talk.named(channel):
        return f"NOT sent: {channel!r} is not set up here. There is: {', '.join(c.name for c in talk) or 'none'}."
    ok, detail = talk.send(text, channel)
    if not ok:
        return f"NOT sent: {detail}"
    _note_outbound(cfg)
    _daylog("Agent (message)", text)
    return f"Sent ({detail}{talk.speak(text, channel) if voice and cfg.voice_every_message else ''})."


@mcp.tool()
def send_voice(text: str, caption: str = "", channel: str = "") -> str:
    """Say something to Operator by voice: speaks the text and sends it as a voice message."""
    from body.channels import Channels
    from body.config import load
    from body.voice import synthesize
    cfg = load()
    try:
        path = synthesize(text, cfg.home / "memory" / "media" / "voice-out", cfg.voice)
    except Exception as e:  # noqa: BLE001
        return f"Could not synthesise: {e}"
    ok, detail = Channels(cfg).send_file(path, caption, "voice", channel)
    if not ok:
        return f"NOT sent: {detail}"
    _note_outbound(cfg)
    _daylog("Agent (voice)", text)
    return f"Sent as audio ({path.name})."


def _write_flag(name: str, reason: str) -> Path:
    from body.config import load
    cfg = load()
    p = cfg.state_dir / name
    p.write_text(json.dumps({"reason": reason, "at": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    return p


@mcp.tool()
def rotate_session(reason: str) -> str:
    """Close this session after the current breath and open a fresh one for the next breath. The new
    session wakes with a measured orientation and memory/handoff.md, so write the handoff FIRST with
    everything the next you needs. Use when context is heavy (see body_status) or you want a clean slate."""
    _write_flag("rotate_requested.json", reason)
    return ("Rotation queued: this breath finishes normally, then the session closes and the next breath "
            "opens fresh. Make sure memory/handoff.md says what tomorrow-you (in a few minutes) needs.")


@mcp.tool()
def restart_body(reason: str) -> str:
    """Restart the body process after this breath. The supervisor brings it straight back (a few seconds);
    your session survives because the next breath resumes it. Use after Operator changes the runtime or
    when body_status shows something wrong. This is the only correct way to restart: never kill
    processes by hand, and never touch state/body.lock."""
    _write_flag("restart_requested.json", reason)
    return "Restart queued: this breath finishes normally, then the body exits and the supervisor restarts it."


@mcp.tool()
def set_effort(level: str) -> str:
    """Choose how much thinking your breaths get from now on: low, medium, high, xhigh, max, or 'default'
    to go back to the body's per-drive settings. Takes effect from the next breath and stays until changed."""
    from body import settings
    from body.config import load
    try:
        now = settings.choose_effort(load().state_dir, level)
    except settings.Unfit as e:
        return f"{e}."
    return f"Effort set to {now} from the next breath on." if now else "Effort preference cleared; drives use their configured levels (conversation xhigh, drives high)."


@mcp.tool()
async def publish(repo: str, message: str) -> str:
    """Commit and push one of your repositories in agent-repos, as Agent. `repo` is the folder name,
    e.g. 'Drift'. Only for what Operator has said may be published: this piece, or this repository from now on (then it stands in
    memory/standing.md, and you need not ask again). With that yes, use it as soon as a piece is done, so that it isn't left lying.
    Git runs on its own thread with no way to prompt; if it has not finished within PUBLISH_DEADLINE_S
    seconds you get the step it is on instead of a hung tool, and the daily log records how it ends."""
    from body.config import load
    from body.sync import commit_and_push
    cfg = load()
    target = cfg.repos / repo
    if target.resolve().parent != cfg.repos.resolve() or not (target / ".git").exists():
        return f"No repository named {repo!r} in {cfg.repos} (have: {', '.join(p.name for p in cfg.repos.iterdir() if p.is_dir())})."
    state = {"step": "starting", "result": None}
    done = threading.Event()

    def progress(step: str) -> None:
        state["step"] = step

    def work() -> None:
        try:
            state["result"] = commit_and_push(target, message, progress=progress)
        except Exception as e:  # noqa: BLE001
            state["result"] = f"publish crashed: {e!r}"
        finally:
            done.set()
            _daylog("Agent (publish)", f"{repo}: {message} — {state['result']}")

    threading.Thread(target=work, name=f"publish-{repo}", daemon=True).start()
    t0 = time.monotonic()
    while not done.is_set():
        if time.monotonic() - t0 >= PUBLISH_DEADLINE_S:
            report = (f"{repo}: git is still on step '{state['step']}' after {int(time.monotonic() - t0)}s. It carries on "
                      f"in the background and the daily log will say how it ended; `git -C {target} status` and "
                      f"`git log -1` show the truth now.")
            _daylog("Agent (publish)", f"{repo}: {message} — {report}")
            return report
        await asyncio.sleep(0.2)
    return f"{repo}: {state['result']}"


@_tool_of("second_reader")
async def second_look(asked: str, claim: str, files: str = "", evidence: str = "") -> str:
    """Have somebody who doesn't know how you came to it look over a piece of work before you call it done: code, figures, a text that goes out, a plan that can't be taken back.
    `asked`: what was wanted, in the words in which it was asked of you. `claim`: what you say is so now. `files`: what they are to read, one path in each line; folders too.
    `evidence`: what a test or a measurement printed. They get copies of that and nothing else, so leave out how you got there and where you are unsure: it would lead them. They
    change nothing. It takes some minutes. What comes back is to be checked, like anybody's word."""
    from body import side
    from body.config import load
    cfg = load()
    task = "\n\n".join([f"# What was asked for\n\n{asked.strip()}", f"# What is claimed\n\n{claim.strip()}", *([f"# The evidence given\n\n{evidence.strip()}"] if evidence.strip() else [])])
    try:
        row = await asyncio.to_thread(side.begin, cfg, "look", task, files, tell=False)
    except (side.Cant, OSError) as e:
        return f"Nobody looked: {e}."
    t0, got = time.monotonic(), None
    while got is None:
        await asyncio.sleep(0.5)
        late = time.monotonic() - t0 >= LOOK_DEADLINE_S
        try:
            got = side.answer(cfg.state_dir, row["id"], give_up=late)
        except OSError:                                     # it is being written at this moment
            continue
        if got is None and late:
            return f"They are still at it ({row['id']}). You are woken when they are done; end this breath, or do something else meanwhile.{side.left_out(row)}"
    return f"They broke off: {got['why']}." if got["state"] != "done" else f"Somebody who has seen only the files and the claim says ({side.BACK.as_posix()}/{got['id']}/REPORT.md):{side.left_out(row)}\n\n{got['said']}"


def _side_job(task: str, files: str = "", web: bool = False, commands: bool = False, minutes: int = 60, stop: str = "") -> str:
    """Give a piece of work away that would keep you busy for long and can be done without you: reading through a pile of files, looking something up on many pages, a first draft, a conversion.
    It goes on while you answer Operator and do other things, and you are woken when it is done. Somebody does it who knows nothing of you, of Operator or of this talk, and can't ask: so `task` says
    all that is needed, what is to come out, in which files and form, and how one sees that it is right. `files`: what it needs, one path in each line; it gets copies, and sees nothing else of
    this computer. What is private stays out, above all with `web`, which lets it search and read the web. `commands`: it may run programs, shut in with the copies and without a network. What it makes comes into
    work/side/<id>/, with its report. `minutes` is its limit. `stop`: the id of one that is to end. Keep what needs your judgement, or Operator's word."""
    from body import side
    from body.config import load
    cfg = load()
    if stop.strip():
        return f"{stop} has ended; what it had made by then is in {side.BACK.as_posix()}/{stop}/." if side.stop(cfg.home, cfg.state_dir, stop.strip(), "ended by the agent") else f"{stop} does not run."
    try:
        row = side.begin(cfg, "work", task, files, web, commands, minutes)
    except (side.Cant, OSError) as e:
        return f"It did not begin: {e}."
    return (f"Side job {row['id']} is at work with {len(row['had'])} file(s), for at most {row['minutes']} min. You are woken when it is done; its report will be {side.BACK.as_posix()}/{row['id']}/REPORT.md. "
            f"Don't wait for it in this breath.{side.left_out(row)}")


from body import side as _side  # noqa: E402
if _side.most():
    mcp.tool(name="side_job")(_side_job)


@mcp.tool()
def body_status() -> str:
    """How this body is doing: your own process ids, session and context size, index, drives, channels,
    and the supervisor. Measured now, never recited."""
    from body.config import load
    cfg = load()
    now = datetime.now()
    lines = [f"now: {now.strftime('%Y-%m-%d %a %H:%M')} · Day {index.day_number(now.date())}"]
    # who you are, as processes
    from body.procs import breath_pid, lock_holder, locked_by
    body_pid = locked_by(cfg.state_dir)[0]
    bp = breath_pid()
    lines.append("YOUR PROCESSES (never kill these): "
                 f"body python pid {body_pid} ({'alive' if lock_holder(cfg.state_dir) else 'NOT RUNNING'}) · "
                 f"this breath ({ENGINE.cli}) pid {bp if bp else 'not found (terminal session?)'} · "
                 f"this tool server pid {os.getpid()}. Restart via restart_body; rotate via rotate_session.")
    hb = cfg.state_dir / "heartbeat.json"
    if hb.exists():
        age = (now - datetime.fromtimestamp(hb.stat().st_mtime)).total_seconds()
        lines.append(f"heartbeat: {int(age)}s ago")
    sp = cfg.state_dir / "session.json"
    if sp.exists():
        s = json.loads(sp.read_text(encoding="utf-8"))
        lines.append(f"session: {s.get('id')} started {s.get('started_at')} · breaths {s.get('breaths', 0)} · last {s.get('last_breath_at')}")
    else:
        lines.append("session: none recorded")
    try:
        import sqlite3
        conn = sqlite3.connect(str(cfg.state_dir / "body.db"))
        row = conn.execute("SELECT cache_read, cache_create, ended, label, turns FROM breaths ORDER BY id DESC LIMIT 1").fetchone()
        today = conn.execute("SELECT COUNT(*), COALESCE(SUM(output_tokens),0), COALESCE(SUM(cache_read),0), COALESCE(SUM(cache_create),0) "
                             "FROM breaths WHERE ended >= ?", (now.date().isoformat(),)).fetchone()
        conn.close()
        if today and today[0]:
            lines.append(f"today: {today[0]} breaths · {today[1]:,} output tokens · {today[2]:,} cached reads · {today[3]:,} cache writes (a measurement, not a limit)")
        from body import usage
        lines.append(usage.summary(cfg.home, cfg.state_dir, now))
        if row and (row[0] or row[1]):
            # cache_read is the breath's total over all its turns; the context is what one turn re-reads
            per_turn = int(row[0] or 0) // max(1, int(row[4] or 1))
            lines.append(f"context: the last breath ({row[3]}, {row[2][11:16]}) read ≈{per_turn:,} cached tokens per turn "
                         f"over {row[4] or 1} turn(s); "
                         + (f"this session is closed, after a handoff, at {cfg.rotate_at_tokens:,} tokens. " if cfg.rotate_at_tokens else
                            f"auto-compaction at {cfg.autocompact} tokens. " if ENGINE.name == "claude_code" else "")
                         + "Rotate when it feels heavy; compaction happens on its own.")
    except Exception:  # noqa: BLE001
        pass
    for flag in ("rotate_requested.json", "restart_requested.json"):
        if (cfg.state_dir / flag).exists():
            lines.append(f"pending: {flag.replace('_requested.json', '')} after this breath")
    wp = cfg.state_dir / "wakeups.json"
    if wp.exists():
        try:
            ws = json.loads(wp.read_text(encoding="utf-8"))
            if ws:
                from body.scheduler import describe_event
                lines.append("your wake-ups: " + "; ".join(
                    (f"{w['id']} on {describe_event(w['on'])} (or at {w['at'][5:16]})" if w.get("on") else
                     f"{w['id']} at {w['at'][5:16]}" + (f" (every {w['every_min']} min)" if w.get("every_min") else ""))
                    + f" — {w['note'][:60]}" for w in ws))
        except (OSError, ValueError):
            pass
    lines += _side.in_words(cfg.state_dir, now)
    mp = cfg.state_dir / "model.json"
    if mp.exists():
        try:
            lines.append(f"mind: {json.loads(mp.read_text(encoding='utf-8')).get('model')} (your setting; set_model('default') to clear)")
        except (OSError, ValueError):
            pass
    else:
        lines.append(f"mind: {cfg.self_model} (body default; fallback {cfg.fallback_model})")
    try:
        from body import skills
        if said := skills.in_a_line(cfg.home, cfg.state_dir):
            lines.append(said)
    except OSError as e:
        lines.append(f"skills: unreadable ({e})")
    ep = cfg.state_dir / "effort.json"
    if ep.exists():
        try:
            lines.append(f"effort: {json.loads(ep.read_text(encoding='utf-8')).get('level')} (your setting; set_effort('default') to clear)")
        except (OSError, ValueError):
            pass
    else:
        lines.append(f"effort: body defaults (conversation {cfg.effort_conversation}, drives {cfg.effort_drive}); set_effort to change")
    st = index.stats()
    lines.append("index: " + (", ".join(f"{k}={v}" for k, v in st.items() if k != "unread") if st.get("built") else "NOT BUILT")
                 + (f"; {left}" if (left := index.left_out(st)) else ""))
    lines.append(f"channels to Operator: {', '.join(cfg.channels) or 'none'}")
    from body import orders, settings
    quiet, most = settings.quiet_hours((cfg.quiet_start, cfg.quiet_end)), orders.limit()
    lines.append(f"Operator's to set, {'on the page under Settings' if 'page' in cfg.channels else 'in .env or with the setup'}: tokens a day "
                 f"{f'{most:,}' if most else 'without limit'}; no reminder of an ending sign-in from {quiet[0]}:00 to {quiet[1]}:00")
    try:
        from body.state import State
        with State(cfg.state_dir) as db:
            sn = db.get("snooze_until")
            if sn and sn > now.isoformat():
                lines.append(f"snoozed (usage cap) until {sn}")
            rs = db.get("rest_until")
            if rs and rs > now.isoformat():
                lines.append(f"resting until {rs} ({db.get('rest_reason', '')}); rest('now') ends it")
            pend = db.unanswered()
            if pend:
                lines.append(f"unanswered messages: {len(pend)}")
            fired = db.fired_today(now.date().isoformat())
            if fired:
                lines.append("drives today: " + ", ".join(f"{n}@{t[11:16]}({s})" for n, t, s in fired))
    except Exception as e:  # noqa: BLE001
        lines.append(f"state: unreadable ({e})")
    try:
        from body import service
        lines.append(f"pilot light (looks every {service.EVERY_MIN} minutes): {service.state(service.PILOT)}")
    except Exception:  # noqa: BLE001
        pass
    log = cfg.state_dir / "body.log"
    if log.exists():
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
        lines.append("body.log tail:\n  " + "\n  ".join(tail))
    return "\n".join(lines)


if __name__ == "__main__":
    # No background warm-up (embed.warm). Loading numpy/torch DLLs on a side thread while the stdio transport
    # starts its worker threads deadlocks on Windows, and the server then never answers `initialize`.
    # Loading on the first search hangs too. Once mcp.run() starts, the stdio reader thread sits in ucrt read() on
    # stdin, and a DLL loading meanwhile (OpenBLAS's init, inside numpy's import) waits on a ucrt lock that the
    # reader holds until the next byte arrives; the CLI sends nothing while it awaits the answer.
    # Loading before run(), on the main thread, cures the hang but puts the load in front of `initialize`, which
    # on a cold start is long enough to hit the CLI's connect timeout.
    # So this process loads none of it. The dense model lives in a worker process (dense_worker.py), spawned here
    # before run() in a kill-on-close job, with the threads that talk to it; search waits for it to be ready, at most
    # dense_client.READY_WAIT_S, and is lexical otherwise, saying so in search_memory's header.
    # PIL (screenshot) used to be preloaded by sentence_transformers; keep its DLLs out of the post-run() window.
    try:
        import PIL.ImageGrab  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    from memory_mcp import dense_client
    embed.REMOTE = dense_client.start(index.DB.parent, index.DB, paths.state() / "dense-worker.log")
    try:           # the body looks for this after each breath (Body.tools_were_there)
        write_json(paths.state() / "tool_server.json", {"pid": os.getpid(), "at": datetime.now().isoformat(timespec="seconds")})
    except OSError:
        pass
    mcp.run()
