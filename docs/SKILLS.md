# Skills: what was worked out once

An agent that wakes anew every day works the same thing out again every week, unless what it found goes somewhere. A skill is where it goes: a folder with a `SKILL.md` that says when it is for and how it is done, and beside it the scripts for what is the same each time. The form is the open one ([agentskills.io](https://agentskills.io)), so they can be carried to other programs and from them.

## How one comes about

1. **From work that has just been done.** Every session opens with the advice to look for a skill before work that may come back, and to keep one when something took several tries or came back a third time. The last breath of a session asks for it once more: what in this day could be easier next time? The agent writes it with `keep_skill`, while it still knows how it went.
2. **From a month of work.** Nobody sees for themselves that they do a thing every Monday. So once a week the body puts the last thirty days in brief, a line for each breath with what it was for, its steps, and how many of them failed. In the one life that this was measured on, that is a fortieth of the records, small enough to be read whole. A clerk reads it, looks up in the records how it went each time, and writes drafts, three at most.
3. **Nothing becomes a skill by itself.** Drafts lie in `tools/skill-drafts/`. The agent takes one, or you do on the page, or it is put aside and not proposed again.

Scripts are not the only way to make the next time easier. The question at the end of a day names the others too: a line put right in a skill that exists, a wake-up that brings the thing by itself, a proposal where the body was in the way.

## What keeps them good

What has been measured of skills that a model writes for itself is sobering, and the rules follow it.

| Found | So here |
|---|---|
| Written before the work, they make it worse by 8 to 11 points; people's own gained 17 ([SkillsBench](https://arxiv.org/abs/2602.12670)) | `keep_skill` wants to know when it was done and how it went, and refuses a plan |
| Learnt from work that was done and then patched, they beat people's own ([SkillEvolver](https://arxiv.org/abs/2605.10500)) | One that exists is never written anew: the tool sends the agent to the file, to change the line that was wrong |
| Learnt from one case they often don't carry over; from several they do ([2606.23127](https://arxiv.org/abs/2606.23127)) | A draft has to name three times at which it was done, and the body looks each of them up in its records. One that isn't borne out is thrown away, and the log says so |
| Most of those that failed had never been opened (SkillsBench) | What says when it is for is checked first, near ones are pointed out, and it is counted which are opened |
| Long lists and long texts do harm | Past 40 the agent is told to join or put aside; a text over 20,000 characters is refused |
| Some help nobody any more once the model is better ([2610.32322](https://arxiv.org/abs/2610.32322)) | `scripts/trial.py --skill NAME` runs its cases with it and without |

Keys are refused, in the steps and in the description.

## Seeing and deciding

The page has them under **Skills**: what is in use, how often each was opened in thirty days, where it came from, what its last trial said; the drafts; what lies aside. `body_status` tells the agent the same in one line. To put one aside is to move its folder to `tools/skills-aside/`, and nothing of it is lost.

Each program looks for skills in a folder of its own, `.claude/skills` or `.agents/skills`. When the engine changes, the body moves them along.

## Is it worth having?

Put two or three cases beside it as `trial.json`, in the form of `config/trials.json`: what somebody asks for, the files that are needed, and how one sees that it was done.

```
python scripts/trial.py --skill weekly-report          what it would take
python scripts/trial.py --skill weekly-report --yes    each case with the skill and without, three times
```

It says whether the work is done with it that isn't without, or with how much less trouble. The answers in `trial.json` are not shown to the runs.

## What was seen so far

In one real life of 826 breaths in a month, with everything about its skills hidden from the clerk, it made three drafts. The records bore out all three, and each was of something for which that agent had long made a skill by itself. That took 79 turns, worth about four dollars at API prices, each week; with fewer breaths it is less, and `skill_mining` in `parts.json` switches it off. What else came back in that month it did not find at once: it makes three at most, and goes on the week after.

Then a case: a bill from meter readings, corrected once by the person it is for, and the same for the next month on another day, with the first one gone. Each row is a few runs of one case, so it shows what happens and not how often it would with you.

| | Kept a skill, with the advice | without | The next bill right, with | without |
|---|---|---|---|---|
| Opus 5.6, on its very first day | 3 of 3 | 0 of 3 | 3 of 3 | 3 of 3 |
| Opus 5.6, after a month | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 |
| Haiku 5.5, on its very first day | 4 of 6 | 0 of 6 | 6 of 6 | 6 of 6 |
| Haiku 5.5, after a month | 5 of 5 | 0 of 5 | 5 of 5 | 4 of 5 |

So a strong model mostly keeps them by itself as soon as there is a tool for it, and a small one needs to be told. The one bill that was wrong is the case in point: nothing had been kept, and the rules of the month before were gone with it. Otherwise both found their way back through the daily log. The second time took them about as many turns with a skill as without, and a few seconds less. Files that were put together once and for all were never made into a skill (3 of 3 with the advice, Opus 5.6). Whether the work of months gets easier is what these trials can't show.
