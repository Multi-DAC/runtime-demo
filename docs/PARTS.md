# Prompt aids

Reminders, overviews and summaries that help the model along. Stronger models tend to need fewer of them, so every aid has a name, a reason and an off switch. Permissions, keys, limits and records are not aids and can't be switched off. With every aid off, the agent still has the tools to write down a promise or a decision, and still sees a memory marked when its check fails.

| Aid | What it does | Without it |
|---|---|---|
| `first_talk` | The agent writes first on day one | You faced an empty page |
| `since_handoff` | Quotes today's log since the handoff | A session opened midday knew nothing of the morning |
| `standing` | Quotes `memory/standing.md`, the rules you gave | Rules vanished overnight or after compaction |
| `goals` | Quotes `memory/goals.md` | Free time went to whatever came last |
| `manner` | Hands voice samples and a letter to a new model | The voice was lost in a model change |
| `timeline` | One line for each of the last seven days | Questions about last week went unchecked |
| `resurfacing` | One memory from a week, a month and a year ago | Old memories were never met again |
| `recall` | Up to three related memories with each message | Decisions nobody mentioned were missed |
| `look_first` | Says to search memory before giving advice | Advice was generic |
| `self_report` | State of the index, usage and engine | The agent quoted outdated figures |
| `nearest` | Shows related memories after a correction | Others based on the old fact stayed wrong |
| `item_tier` | Ranks memories separately from logs | Log entries crowded them out |
| `summaries` | Daily, weekly and monthly summaries | The timeline and long-range questions had no source |
| `make_easier` | Asks for a skill after repeated work | The same problem was solved again |
| `skill_mining` | Drafts skills from a month of work | Nobody noticed the weekly routine |
| `projects` | Shows each long job's goal, next step and failed attempts | A failed approach was tried again weeks later |
| `self_check` | Opens a session with the memories that no longer hold | A memory of where something lies stayed wrong |
| `outcomes` | Brings back a prediction on its day | The agent never learned how its advice turned out |
| `promises` | Opens a session with every promise not yet kept | One forgetful handoff was the end of it |
| `on_record` | Asks before a session closes what isn't on record yet | Records were only as complete as the habit of writing them |
| `overlooked` | Shows what was promised, decided or corrected and stands only in the log. The background job that sums up each day looks for it | A session that broke off took it along |
| `second_reader` | Has a fresh session read work before it counts as done | The author read over the mistake |

## Switch them

In `parts.json` in the agent's home, or on the web page under **Settings**:

```json
{
  "*": {"resurfacing": false},
  "claude-opus-*": {"*": false, "since_handoff": true, "standing": true}
}
```

The outer key is a model, the inner one an aid, and the more specific entry wins. Changes apply from the next session. A mistake in the file switches nothing off and is reported.

## Test them

```bash
python scripts/trial.py                                        # Each aid and its cost in tokens
python scripts/trial.py --yes                                  # All on against all off
python scripts/trial.py --yes --without timeline,resurfacing   # All on against all but these
```

Every case runs three times each way, in a throwaway home with the real model. Twenty-one cases are few, so the report also says how large a loss could go unseen. Ten cases from your agent's real work are worth more: write them like `config/trials.json` and pass them with `--cases`.

On Opus 5.6, `standing`, `goals` and `since_handoff` made the difference; on Haiku 5.5, `self_check` did too. See [Benchmarks](BENCHMARKS.md#prompt-aids).

## Add one

Gate it with `parts.on("name")` and add a line to `body/parts.py` with the reason. If you can't say what went wrong without it, leave it out. If it prevents harm or data loss, it isn't an aid and gets no switch.
