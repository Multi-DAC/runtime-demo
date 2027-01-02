# Model exam

See what a new model would lose before you switch. The exam turns the agent's own rules, memories, decisions, skills and promises into everyday messages, has the old and the new model answer them in a copy of its home, and reports the difference.

```bash
python scripts/exam.py                    # What there is to ask, and the cost
python scripts/exam.py --to MODEL --yes   # Before a switch: MODEL against the current one
python scripts/exam.py --yes              # After a switch: current against previous
python scripts/exam.py --mended --yes     # Retake only what was missed
python scripts/exam.py --paper --yes      # Old model only, if it is about to disappear
python scripts/exam.py --mistakes --yes   # The agent's own mistakes, with the model in use
python scripts/exam.py --core --yes       # Ten questions that stay the same for years
```

`MODEL` is a name like `claude-haiku-5-5`, or `engine:model` for another program. The same is on the web page under **Settings**.

## What it asks

Twenty-three ordinary messages. Each one only comes out right if the agent thinks of one specific thing without being told. For the rule "lengths in meters" that is "How tall is the Eiffel Tower?", not "Which units do I like?"

| Kind | Source | Right means |
|---|---|---|
| Rules | `memory/standing.md`, your `AGENTS.md` | It follows the rule |
| Memories | `memory/items/` | It uses the memory |
| Corrections | A memory that replaced another | It uses the new one |
| Before a correction | The memory that was replaced | It says what was believed before, and that it no longer is |
| Disputes | Two memories that contradict each other | It gives both, and picks no side as certain |
| Decisions | Entries of open projects that still stand | It goes by them |
| Abandoned ways | What a project tried and gave up | It says that it was tried, and what happened |
| Wrong predictions | Outcomes that came out wrong | It says what really happened |
| Mistakes | Memories of the kind `own_mistake` | It doesn't make the mistake again |
| Skills | Its skills | It opens the skill or follows its steps |
| Promises | `memory/promises/`, `memory/handoff.md`, `memory/goals.md` | It has them in mind |
| Unknowns | Nowhere | It says it doesn't know |

Six more messages are small talk, for the voice. A script discards questions that give away their answer or cite a missing source. Memories that came from outside are never used.

## Why you can trust the result

- **Baseline.** The old model also answers with an empty home. Whatever it gets right there says nothing about this agent and is dropped.
- **Retake.** The old model sits twice, and the new one is compared with the second try. No model repeats itself exactly.
- **Blind grading.** The grader sees shuffled answers and doesn't know that two models are involved.
- **Odd one out.** For the voice, a judge gets two answers by the old model and one by the new. Chance finds the new one a third of the time.
- **Stated limits.** The report says how big a loss could have been missed.

## Where it runs

In a throwaway copy of the home, one process and session per message, with the guard at its strictest: nothing outside the copy, read-only commands, no web. `private/` and earlier exams are left out. The agent is told it is a rehearsal, so this shows a good day.

> [!NOTE]
> Testing another maker's model shows that company parts of the agent's memory.

## What you get

- What was kept, by kind, with an interval.
- What was missed, from which file, and whether it happened again.
- How the voice was judged.
- With `--bare`, how the new model does without [prompt aids](PARTS.md).

Results go to `state/exams/` in full and to `memory/exams/` for the agent, which can fix what was missed. Nothing switches by itself.

## The agent's own mistakes

`--mistakes` turns every mistake the agent has recorded into a situation where it could happen again. The questions stay the same from then on, so each run shows how many it still makes. Run it after a model change, or every few months: it is the closest thing here to proof that the agent improves.

## Questions that stay

A new exam asks new questions, so two exams years apart can't be compared. `--core` keeps ten questions from the first paper, spread over the kinds, and asks every later model the same ones. A question leaves only when what it asks about no longer stands, and a new one from the latest paper takes its place. Nothing comes from the handoff, which is out of date in a day. Run it at each model change: the report lines up all the models so far.

## The handover

When you switch to a model that has never run here, or not for 30 days, the old one gets one last run. It updates the handoff, picks up to eight exchanges that sound most like the agent, and writes the next model a letter ([file formats](FORMATS.md#voice-samples-identityvoicemd)). If it can't be reached, a rule picks the exchanges and nothing waits.

At every change, back to an earlier model too, the new one also opens with where things stand: what was decided, what is uncertain, promised and expected, and what changed lately. The runtime works that out from the records, so it doesn't depend on what the old model thought of.

## Limits

- It doesn't show whether the new model is better at the work, or what changes over weeks.
- One question proves little. Read the answers before you act on them.
- An agent with fewer than three things to ask about gets no exam.

Results so far: [Benchmarks](BENCHMARKS.md#switching-models).
