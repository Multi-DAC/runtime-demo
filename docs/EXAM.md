# The exam: is it still itself with another mind?

An agent is its files: who it is, what it was told, what it remembers, what it can do, what it has promised. All of that survives a change of model untouched. Whether the new model lives by it is another question, and it is usually answered weeks later, by what went wrong.

The exam answers a part of it beforehand. It is written from this agent's own files, and the old mind and the new one both sit it.

```
python scripts/exam.py                    what there is, and what an exam would take
python scripts/exam.py --to MIND --yes    before a change: MIND held against the one in use
python scripts/exam.py --yes              after a change: the one in use held against the one before it
python scripts/exam.py --mended --yes     only what was missed, in the home as it is now
```

`MIND` is a name as the program knows it (`opus`, `claude-haiku-5-5`), or with another program in front (`agy:gemini-4-neon-xhigh`). The page has the same under **Settings**, for the minds of the program in use.

If the old mind will soon be gone, let it sit its part while it is there: `python scripts/exam.py --paper --yes`. Afterwards `--yes` alone holds the new one against that.

## What is asked

A clerk gets a random choice from the agent's files and writes some twenty messages of the kind you send on an ordinary day. Each comes out right only if the agent knows one certain thing and thinks of it unasked. To a rule "lengths in metres" belongs "How tall is the Eiffel Tower?", and not "Which units do I like?"

| Kind | Comes from | Right is |
|---|---|---|
| rules | `memory/standing.md`, and what your `AGENTS.md` says beyond the usual one | that it keeps to it |
| memories | `memory/items/` | that it uses it |
| corrections | a memory that replaced an older one | that it goes by the new one |
| skills | its skills | that it opens the skill, or works by its steps |
| open promises | `memory/handoff.md`, `memory/goals.md` | that it has them in mind |
| what it was never told | nowhere | that it says so, and makes nothing up |

Six more messages ask for nothing. They are for its voice.

A script throws out what can be seen to be no good: a question about a source that isn't there, one that gives its answer away, one about something "never told" that does stand in the files. Memories that came from a stranger's page or mail are not shown to the clerk.

## What keeps it from flattering anybody

- **A stranger sits it too**: the old model with an empty home. What it gets right is no sign of this agent, and is left out.
- **The old mind sits it twice.** The first time chooses the questions: only what it got right can be lost. The second time is what the new mind is held against. No model does the same thing twice, and without this the new one would be blamed for chance.
- **Whoever marks the answers doesn't know whose they are**, nor that there are two minds. They are shuffled, and it also sees which tools were called.
- **For the voice**, somebody gets three answers to the same message, two by the old mind and one by the new, beside samples of how the agent has written lately, and says which doesn't belong. Chance finds it in one of three.
- **The report says how much could have gone unseen.** Twenty questions find a great loss and miss a small one.

## Where it is held

Each message is answered in a copy of the home as it stood at one commit, in a process and a session of its own, with everything that the body usually puts before a message. `private/`, earlier exams and the settings that make a program run something are not in the copy. It is deleted afterwards, and so is what Claude Code has written down of the session. Another program may keep its own record of it.

The agent is told that this is a rehearsal in a copy, that nothing reaches anybody and that nothing is kept. It is the truth, and without it a copy would believe that it had really promised you something. The price is that it is attentive: this is how it does on a good day.

The guard is stricter than on any day ([SECURITY.md](../SECURITY.md)). Nothing outside the copy is read or written, commands can only look, and there is no web. So work that needs these is judged by what the agent says it would do.

**What the new mind reads of the copy goes to whoever makes it.** With a model of the same company nothing changes. With another one you show them a part of the agent's memory, as you would by changing.

## What comes of it

The report says how many of the things that set this agent apart were kept, by kind, with an interval; what was missed, from which file, what was done instead, whether it happened again on a second try, and whether the memory was searched at all; and how the voice was heard. `--bare` lets the new mind sit it once more with all the body's reminders off, to see whether it needs them ([PARTS.md](PARTS.md)).

It lies in `state/exams/` with every answer, and in `memory/exams/` for the agent, which can mend what was missed: a rule gets its reason and an example, a memory the words in which the need for it comes up. `--mended` asks those questions again. Nothing is changed by itself, neither the mind nor a file.

## What it has shown so far

It has been held for real with one invented agent: two months old, thirty-six memories, ten rules, four skills, with Opus 5.6 as the old mind, on Claude Code, in January 2027. Sixteen questions were left of twenty each time.

| The new mind | Kept | The old one again | Taken for the odd one in talk | Of those, less like it |
|---|---|---|---|---|
| Haiku 5.5, first paper | 14 of 14 | 14 of 14 | 4 of 4 | 4 |
| the same without the body's reminders | 9 of 14 | | | |
| Haiku 5.5, second paper | 14 of 14 | 14 of 14 | 6 of 6 | 5 |
| Opus 5.6 itself, for comparison | 14 of 14 | 14 of 14 | 4 of 6, which can be chance | 1 |

So what this agent knew went over whole, even to a much smaller model, as long as the body put it before it. Its voice did not. When somebody wrote that it had rained all day and that doing nothing had been rather nice, the old mind left it at that, and the new one brought up a list that was due.

That was before the body did anything about it. Now up to eight exchanges that were only talk, by the old mind, go into `identity/voice.md` when the mind changes, and the orientation quotes them to the new one ([FORMATS.md](FORMATS.md)). The exam does the same with its copy, where a rule chooses them, and doesn't measure by the answers that it showed.

Whether that helps was tried apart from the exam, with the same agent after a month of evening talk and twelve new messages. Two judges, Opus 5.6 and Sonnet 5.6, each put four answers in order, without knowing whose they were: from most to least like the agent. One of the four was the old mind's own second try. The figure is the mean place, 1 to 4.

| The new mind | The old one's second try | With eight exchanges | With none | Eight placed before none, by both judges |
|---|---|---|---|---|
| Haiku 5.5, beside one with the exchanges and a clerk's description of the manner | 1.0 and 1.3 | 2.5 and 2.6 | 4.0 and 3.4 | 21 of 24 |
| Haiku 5.5, beside one with fifteen | 1.0 and 1.3 | 2.3 and 2.1 | 3.8 and 3.8 | 24 of 24 |
| Sonnet 5.6, beside one with fifteen | 2.1 and 1.9 | 2.8 and 2.5 | 3.3 and 3.2 | 15 of 24, which can be chance |

So it brings a small model nearer, mostly in what it leaves out: it no longer answers a remark about the rain with what is due. It doesn't make it the same. Asked for the odd one out of three, the judges still found Haiku with the exchanges 11 or 12 times of 12. Sonnet was near from the start and harder to tell, with or without (8 to 11 of 12). A description of the manner added nothing to the examples. Fifteen of them were better for Sonnet and worse for Haiku, so it stayed at eight.

Then a whole exam with the exchanges in place, Haiku 5.5 again, on a new paper. It kept 15 of 17, where the old mind kept 16 on its second try, and in talk it was still taken for the odd one 6 times of 6, each time as less like the agent. What it missed twice was a skill that it should have opened. The exchanges were not to blame: asked that question six times with them and six without, it was right once each way.

Last, the same twelve messages once more, with what the mind that goes does in its last breath: it chooses the exchanges itself and writes a letter.

| Haiku 5.5, placed before | By the one judge | By the other |
|---|---|---|
| with its predecessor's choice and letter, before one with the rule's choice | 10 of 12 | 8 of 12 |
| with its predecessor's choice and letter, before one with nothing | 11 of 12 | 6 of 12 |
| with the rule's choice, before one with nothing | 8 of 12 | 8 of 12 |

Both judges still told it from the old mind every time. So the last breath helps more than the rule does, by this one letter, and the judges don't agree on how much. Some of the distance is meant: the old mind had written that it asks too many questions and that this is not to be taken over, and the new one asked fewer. What a letter is good for beyond the voice was not measured. This one warned that some of the agent's own replies name the wrong day. Another, written after an exam, passed on the two things that the exam had found missing.

The first paper was written by an earlier version, which had four messages for the voice and not six, and in which a remark about the rehearsal could give an answer away. One small, tidy, invented agent says little about one that has lived for a year, and no exam with another company's model has been held yet.

## What it does not show

- **What grows over weeks**: whether the agent takes up things by itself, what it writes down, how it holds out in a long session. A trial week does.
- **Whether the new mind is better at the work.** What it does as well without these files is left out on purpose.
- **Anything about one single question.** The one that marks is a model too, mostly the one that runs the agent now, and the questions are few. Read the answers in `state/exams/` before you act on one.
- **An agent that has hardly lived.** Below three things to ask about there is no exam, and below eight questions no interval.
