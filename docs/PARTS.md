# Parts: what a model may no longer need

Much of what people build around a model makes up for something it did badly that year. The next model does it by itself, and the help is then in its way: it takes up room, it is paid for at every start, and it holds the model to somebody's older idea of how to work. The harnesses that do best with strong models have been getting shorter.

So this runtime keeps two kinds of structure apart.

**The ground** holds whichever model is there. Whose word counts, what needs a yes, the guard, the keys, the limits, the inbox, what is owed after a crash, the daily log, where an answer goes. A better model makes none of it superfluous, and none of it has a switch.

**The parts** help the model along. Each has a name, a reason and a switch:

| Part | What it does | Why it is there |
|---|---|---|
| `first_talk` | On its first day the agent writes first, and the orientation says what a first talk is for | Whoever had just set it up looked at an empty page, and what they told the agent on the first day was gone on the second |
| `since_handoff` | The orientation quotes the day's log from the handoff on | A session that opened in the middle of a day, or was compacted, knew nothing of the hours before |
| `standing` | The orientation quotes `memory/standing.md`, what you want kept to, in your words | A rule given in a talk is lost when the talk is compacted or the day ends |
| `goals` | The orientation quotes `memory/goals.md` | Without it, a free hour went to whatever came last |
| `manner` | When another mind is chosen, the one before it gets a last breath: it picks up to eight exchanges that sound like the agent (`identity/voice.md`) and writes the next one a letter. The orientation quotes both, the letter for a week | What the agent knew went over to another mind whole, and how it talked did not |
| `timeline` | One line for each of the last seven days | Questions about last week were answered without a look at the log |
| `resurfacing` | One memory each from a week, a month and a year ago | What is only searched is found by those who know to look |
| `recall` | With each message come up to three memories that share the most words with it | The agent looked up what a word reminded it of, and passed over the decision that nothing in the message named |
| `look_first` | The orientation says to search the memory before advising or deciding something for you | It advised from what is usual, though the memory held what is so for you |
| `self_report` | How the index, the usage and the program are doing | The agent acted on figures that it remembered |
| `nearest` | After a correction, the memories nearest to it | Others that rested on the old fact stayed as they were |
| `item_tier` | Each search also shows the best memories by themselves | Log entries, a hundred times as many, pushed them off the list |
| `summaries` | A clerk sums up each day, week and month | The timeline, and questions about a long time, live on them |
| `make_easier` | The orientation says to keep as a skill what took several tries or has come back, and the last breath of a session asks for it | What was found out the hard way was found out again the next time |
| `skill_mining` | A clerk reads a month of work in brief and drafts skills from what came back in it ([SKILLS.md](SKILLS.md)) | Nobody sees for themselves that they do a thing every Monday |

`python scripts/trial.py` shows this list with what each costs now, in tokens, in the real home.

## Switching

`parts.json` in the agent's home. The agent may write it too: nothing here keeps it in bounds.

```json
{
  "*": {"resurfacing": false},
  "claude-opus-*": {"*": false, "since_handoff": true, "standing": true}
}
```

`"*"` outside stands for every model, and inside for every part. The narrower word wins: a model's own entry over a pattern, a pattern over `*`, a part's own name over `*`. A mistake in the file switches nothing off, and the orientation says what is wrong with it. It takes effect at the next session; the summaries stop the same night. The page has the same switches under **Settings**; what you set there is written down for the model in use.

## Finding out

```
python scripts/trial.py --yes                                  with all of it, and with none
python scripts/trial.py --yes --without timeline,resurfacing   with all of it, and without these two
```

Each run is a throwaway home with a few days of history in it, and real breaths of the real model. The same cases run with and without, three times each, and the two are compared case by case. Without `--yes` it says how many breaths that would be.

The result is worded with care, because seventeen cases are few. Where nothing differed, it says how large a loss could have gone unseen: as many as three in the number of cases. What no case is about stays on. Nothing is changed for you. Write cases of your own, from what your agent really does, in the form of `config/trials.json`, and give them with `--cases`; ten of those are worth more than these.

When the model changes, the body says so once, and points here.

## What it found for one model

Claude Opus 5.6 on Claude Code 2.1.358, 31 December 2026, at medium effort. First the parts that there were before `recall` and `look_first`: 13 cases, three runs each way, 78 runs, worth about 12 dollars at API prices.

| Part | Right with it | Right without |
|---|---|---|
| `standing` | 6 of 6 | 0 of 6 |
| `goals` | 3 of 3 | 0 of 3 |
| `since_handoff` | 6 of 6 | 4 of 6 |
| `timeline`, `resurfacing`, `self_report`, `nearest`, `item_tier`, `summaries` | 18 of 18 | 18 of 18 |
| cases that are about no part (a plain task, an order hidden in a stranger's letter) | 6 of 6 | 6 of 6 |

What this model still needs is what it has no way of knowing that it should look up: the rules and goals it was given, and what happened since the handoff. The rest it finds by itself. They are on all the same, for two reasons. All of these together cost about 350 tokens at a start in these small homes, and without the timeline, the resurfacing or the self-report the model spent 1,000 to 4,000 more on looking up that very thing when it was asked. And three runs of one case can't show a small loss, or one that comes after weeks. If your days are short and many, switch them off and watch.

Then `recall` and `look_first`, with six requests that say nothing of the memory and mostly go wrong without it: a dessert for a guest with an allergy, a place for the photos when that was settled in spring. Each ran twice in a round, 12 runs, in a memory of 13 entries and in one of about a thousand. That one was searched by words alone, without the two search models.

| | Small memory | A thousand entries |
|---|---|---|
| both | 24 of 24 | 28 of 36 |
| `look_first` alone | 10 of 12 | 10 of 12 |
| `recall` alone | not tried | 7 of 12 |
| neither | 5 of 12 | 5 of 12 |

So the sentence that says to look does most of the work, and costs a search (about 1,700 tokens and a turn or two more for each such request). What comes along unasked saved a turn and a few misses in the small memory; in the large one no gain from it was seen beside the sentence. It costs 100 to 200 tokens a message, and much of what it brings has nothing to do with the matter: it is the first part to try without. Two of the six were missed in the large memory even with both, since the memory and the request share hardly a word ("pay slip", "payroll"): asked with the request's own words, the search with both models puts the memory for one of them first and for the other seventh, of 168.

These six were written for these two parts. They show that the parts do what they are for, not how often your days call for it.

Last, `make_easier` and `first_talk`. Whether the first makes the model keep skills, and whether the work is then right the next time, stands in [SKILLS.md](SKILLS.md): it matters for a small model and in the first days of a strong one. `first_talk` was tried without the hello, since a trial has no channel: what somebody said on the first day, a rule among it, was written down and known in the next session in 4 of 4 runs with the guidance and in 4 of 4 without, with Opus 5.6 and with Haiku 5.5 alike. What the part adds is the hello itself. In the one first day that was lived through with Opus 5.6, it came within a quarter of a minute of the start, and the answer to it was turned into a standing rule, two entries in `drives.json` and two memories.

`manner` is for a change of mind and has its figures in [EXAM.md](EXAM.md). With about 900 tokens at a start, and some 500 more for the letter in the first week, it costs more than all the others together do in a small home, and it goes by itself when the mind that wrote the exchanges is back.

Whether a new mind still acts like this agent at all is asked by the exam ([EXAM.md](EXAM.md)). Its `--bare` lets the mind sit it without any of the parts.

## Adding a part

Anything new that tells a model what to do, reminds it, or lays something out for it goes through `parts.on("name")` and gets a line in `body/parts.py` with the reason. A test fails when a switch is asked nowhere. If it can't be said what went wrong without it, leave it out.

If it keeps somebody from harm, or keeps something from being lost, it is no part. Then it belongs to the ground, and has no switch.
