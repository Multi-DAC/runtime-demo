# Parts: what a model may no longer need

Much of what people build around a model makes up for something it did badly that year. The next model does it by itself, and the help is then in its way: it takes up room, it is paid for at every start, and it holds the model to somebody's older idea of how to work. The harnesses that do best with strong models have been getting shorter.

So this runtime keeps two kinds of structure apart.

**The ground** holds whichever model is there. Whose word counts, what needs a yes, the guard, the keys, the limits, the inbox, what is owed after a crash, the daily log, where an answer goes. A better model makes none of it superfluous, and none of it has a switch.

**The parts** help the model along. Each has a name, a reason and a switch:

| Part | What it does | Why it is there |
|---|---|---|
| `since_handoff` | The orientation quotes the day's log from the handoff on | A session that opened in the middle of a day, or was compacted, knew nothing of the hours before |
| `standing` | The orientation quotes `memory/standing.md`, what you want kept to, in your words | A rule given in a talk is lost when the talk is compacted or the day ends |
| `goals` | The orientation quotes `memory/goals.md` | Without it, a free hour went to whatever came last |
| `timeline` | One line for each of the last seven days | Questions about last week were answered without a look at the log |
| `resurfacing` | One memory each from a week, a month and a year ago | What is only searched is found by those who know to look |
| `self_report` | How the index, the usage and the program are doing | The agent acted on figures that it remembered |
| `nearest` | After a correction, the memories nearest to it | Others that rested on the old fact stayed as they were |
| `item_tier` | Each search also shows the best memories by themselves | Log entries, a hundred times as many, pushed them off the list |
| `summaries` | A clerk sums up each day, week and month | The timeline, and questions about a long time, live on them |
| `skill_mining` | A clerk looks for habits in the week's log that could become skills | Work was worked out anew each time |

`python scripts/trial.py` shows this list with what each costs now, in tokens, in the real home.

## Switching

`parts.json` in the agent's home. The agent may write it too: nothing here keeps it in bounds.

```json
{
  "*": {"resurfacing": false},
  "claude-opus-*": {"*": false, "since_handoff": true, "standing": true}
}
```

`"*"` outside stands for every model, and inside for every part. The narrower word wins: a model's own entry over a pattern, a pattern over `*`, a part's own name over `*`. A mistake in the file switches nothing off, and the orientation says what is wrong with it. It takes effect at the next session; the summaries stop the same night.

## Finding out

```
python scripts/trial.py --yes                                  with all of it, and with none
python scripts/trial.py --yes --without timeline,resurfacing   with all of it, and without these two
```

Each run is a throwaway home with a few days of history in it, and real breaths of the real model. The same cases run with and without, three times each, and the two are compared case by case. Without `--yes` it says how many breaths that would be.

The result is worded with care, because thirteen cases are few. Where nothing differed, it says how large a loss could have gone unseen: as many as three in the number of cases. What no case is about stays on. Nothing is changed for you. Write cases of your own, from what your agent really does, in the form of `config/trials.json`, and give them with `--cases`; ten of those are worth more than these.

When the model changes, the body says so once, and points here.

## What it found for one model

Claude Opus 5.6 on Claude Code 2.1.358, 31 December 2026, at medium effort: 13 cases, three runs each way, 78 runs, worth about 12 dollars at API prices.

| Part | Right with it | Right without |
|---|---|---|
| `standing` | 6 of 6 | 0 of 6 |
| `goals` | 3 of 3 | 0 of 3 |
| `since_handoff` | 6 of 6 | 4 of 6 |
| `timeline`, `resurfacing`, `self_report`, `nearest`, `item_tier`, `summaries` | 18 of 18 | 18 of 18 |
| cases that are about no part (a plain task, an order hidden in a stranger's letter) | 6 of 6 | 6 of 6 |

What this model still needs is what it has no way of knowing that it should look up: the rules and goals it was given, and what happened since the handoff. The rest it finds by itself. They are on all the same, for two reasons. All ten together cost about 350 tokens at a start in these small homes, and without the timeline, the resurfacing or the self-report the model spent 1,000 to 4,000 more on looking up that very thing when it was asked. And three runs of one case can't show a small loss, or one that comes after weeks. If your days are short and many, switch them off and watch.

## Adding a part

Anything new that tells a model what to do, reminds it, or lays something out for it goes through `parts.on("name")` and gets a line in `body/parts.py` with the reason. A test fails when a switch is asked nowhere. If it can't be said what went wrong without it, leave it out.

If it keeps somebody from harm, or keeps something from being lost, it is no part. Then it belongs to the ground, and has no switch.
