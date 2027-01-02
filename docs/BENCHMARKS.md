# Benchmarks

Everything measured so far, with sample sizes and limits. All runs are from December 2026 and January 2027. Unless noted, the agent is invented and the engine is Claude Code.

| Question | Result | Sample |
|---|---|---|
| Does search find the right memory? | 74.3% recall@5 on LoCoMo, 97.6% on LongMemEval-S | 400 and 80 questions |
| Does the agent use a memory nobody mentioned? | 42% → 100% in a small memory, 42% → 78% in a large one | 12 to 36 runs |
| Does a new model keep the agent's rules and memories? | 43 of 45 kept, Opus 5.6 → Haiku 5.5 | 3 exams |
| Does it still sound the same? | Closer with help, still distinguishable | 12 messages, 2 judges |
| Which prompt aids does Opus 5.6 need? | 3 of 9 made a difference | 78 runs |
| Does it keep its own skills? | Opus yes; Haiku only when advised | 38 runs |
| Do checks catch outdated memories? | Haiku 18 of 18 right with them, 15 of 18 without; Opus 6 of 6 either way | 48 runs |
| Do project records and predictions help? | No gain in short tests | 32 runs |
| Is an old log entry shown with what holds now? | 33 of 38, before 0 of 38 | 20 corrected facts |
| Does the nightly job find what nobody wrote down? | All four things in 6 of 6 runs | 18 invented days |
| Does a second reader find mistakes? | 130 faults in code that had passed its tests | 12 passes |

## Memory search

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/recall-dark.svg">
  <img src="assets/recall-light.svg" alt="Recall at 5 by search stage, on LoCoMo and LongMemEval-S" width="100%">
</picture>

| | LoCoMo recall@5 | LoCoMo nDCG@10 | LongMemEval-S recall@5 |
|---|---|---|---|
| Keywords (BM25) | 51.1 | 47.0 | 90.5 |
| Embeddings | 53.9 | 47.8 | 97.3 |
| Both, fused | 55.0 | 50.4 | 96.1 |
| Fused + reranker | **74.3** (95% CI 70.3 to 78.4) | **65.6** | **97.6** |

- The reranker adds 19.3 points on LoCoMo (95% CI 15.5 to 23.2).
- This is retrieval, not answer accuracy. Other projects count hits differently, so their scores don't belong in the same table.
- With a graphics card, a question took 422 ms (median).

Reproduce it with `python tests/benchmark_recall.py FOLDER`; the file says which two datasets to download.

## Unprompted recall

Six requests that say nothing about the memory and usually go wrong without it, such as a dessert for a guest with an allergy. Opus 5.6.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/unprompted-dark.svg">
  <img src="assets/unprompted-light.svg" alt="Right answers with prompt aids off and on, in a small and a large memory" width="100%">
</picture>

| Aids on | 13 memories | About 1,000 memories |
|---|---|---|
| `look_first` and `recall` | 24 of 24 | 28 of 36 |
| `look_first` only | 10 of 12 | 10 of 12 |
| `recall` only | not run | 7 of 12 |
| Neither | 5 of 12 | 5 of 12 |

- `look_first`, one sentence in the prompt, does most of the work. It costs a search: about 1,700 tokens.
- `recall` costs 100 to 200 tokens per message and showed no extra gain in the large memory. Try turning it off first.
- The large memory was searched by keywords only.
- These requests were written for these two aids. They show the aids work, not how often your days need them.

## Switching models

An [exam](EXAM.md) written from the agent's own files, before and after a switch from Opus 5.6.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/switch-dark.svg">
  <img src="assets/switch-light.svg" alt="Share of rules, memories, skills and promises kept after the switch" width="100%">
</picture>

| New model | Kept | Opus 5.6, retake | Picked as the odd voice out |
|---|---|---|---|
| Haiku 5.5, exam 1 | 14 of 14 | 14 of 14 | 4 of 4 |
| Haiku 5.5, exam 1, aids off | 9 of 14 | | |
| Haiku 5.5, exam 2 | 14 of 14 | 14 of 14 | 6 of 6 |
| Haiku 5.5, exam 3, with voice samples | 15 of 17 | 16 of 17 | 6 of 6 |
| Opus 5.6 against itself (control) | 14 of 14 | 14 of 14 | 4 of 6 |

Knowledge carried over to a much smaller model, as long as the runtime put it in front of it. The voice did not. Both misses in exam 3 were one skill that Haiku should have opened.

## Voice

Twelve new messages after a month of small talk. Two blind judges, Opus 5.6 and Sonnet 5.6, ranked the answers by how much they sounded like the agent.

| Comparison | Preferred | Chance |
|---|---|---|
| Haiku with 8 voice samples, over Haiku with none (three rounds) | 61 of 72 | 36 |
| Haiku with samples and letter chosen by Opus, over samples chosen by rule | 18 of 24 | 12 |
| Haiku with samples and letter chosen by Opus, over Haiku with none | 17 of 24 | 12 |
| Sonnet with 8 voice samples, over Sonnet with none | 15 of 24 | 12 |

- **Closer, not the same.** Asked for the odd one out, the judges still found Haiku 11 or 12 times out of 12.
- The judges disagree on the letter: Opus preferred it over nothing 11 times of 12, Sonnet 6 of 12.
- Sonnet was hard to tell from Opus with or without samples.
- 15 samples instead of 8 helped Sonnet and hurt Haiku. A written description of the voice added nothing.
- A letter can also carry facts. One warned that some old replies name the wrong day.

## Prompt aids

Thirteen cases, three runs each, aids on and off. Opus 5.6 at medium effort, about $12 at API prices.

| Aid | Right with it | Right without |
|---|---|---|
| `standing` (rules you gave) | 6 of 6 | 0 of 6 |
| `goals` | 3 of 3 | 0 of 3 |
| `since_handoff` (today's log) | 6 of 6 | 4 of 6 |
| `timeline`, `resurfacing`, `self_report`, `nearest`, `item_tier`, `summaries` | 18 of 18 | 18 of 18 |
| Control cases, about no aid | 6 of 6 | 6 of 6 |

A strong model needs what it can't know to look up: your rules, its goals and today so far. The other aids stay on because they are cheap: all of them together cost about 350 tokens at session start. Without the timeline, resurfacing or self-report, the model spent 1,000 to 4,000 extra tokens looking the same thing up.

`first_talk` made no difference to what was remembered from day one (4 of 4 with and without, on both Opus and Haiku). It adds the first hello. Voice samples cost about 900 tokens per session after a model change, and the letter about 500 more in its first week.

## Memories that check themselves

Six requests whose answer depends on an old memory. In five the facts had changed, in one they still held. Haiku 5.5, three runs each way.

| | With the check | Without |
|---|---|---|
| Flour for a recipe that was changed | 3 of 3 | 0 of 3 |
| The other five | 15 of 15 | 15 of 15 |

- Without the check, Haiku read "500 g of spelt", found it plausible and named the wrong flour without looking. With it, the memory arrived marked as outdated, and Haiku looked at the recipe.
- Opus 5.6 got all six right either way, one run each. It looks things up by itself. One answer was first counted as wrong by a faulty rule in the case, and as right after reading it.
- A Haiku run took 27 seconds and 27,400 tokens with the checks, 23 seconds and 23,600 without.

## Projects and predictions

Four cases: a project taken up again, long work a week later, the day a prediction falls due, and advice worth following up.

| | With the aid | Without |
|---|---|---|
| The first three, Haiku 5.5 | 9 of 9 | 9 of 9 |
| The first three, Opus 5.6 | 3 of 3 | 3 of 3 |
| Wrote down what it expected of its advice, Haiku 5.5 | 0 of 3 | no tool for it |
| The same, Opus 5.6 | 1 of 1 | no tool for it |

No gain in right answers. In a small home, a search finds the same record. Both aids are meant for work that lasts weeks, and that has not been tried.

## Corrected facts in old logs

Twenty invented facts, each stated in old daily logs and corrected two days ago, among 90 days of other entries. One everyday question for each, keyword search.

| | Before | Now |
|---|---|---|
| Old entries shown in the results | 38 | 38 |
| Of those, without a word about the correction | 38 | 5 |
| Questions where such an entry came first | 2 of 20 | 1 of 20 |

- The five say the old thing in quite different words ("Tomatoes: south wall, as agreed").
- Of 54 entries about the same things that were not outdated, two were marked as well. Both markers were harmless: they named a true fact.
- The rule was adjusted on twelve of the facts. On the other eight, 13 of 16 old entries were recognized.
- A search still takes under 20 ms.

[Teiresias](https://github.com/nekyialabs/teiresias) measured the same problem in its own memory first, which is where the idea comes from.

## What nobody wrote down

An invented day whose session broke off, with one promise, one decision, one rule and one correction among everyday talk. The nightly summary job reads it once.

| | Haiku 5.5 | Opus 5.6 |
|---|---|---|
| Nothing was written down: found all four | 4 of 4 | 2 of 2 |
| All of it was on record: named nothing | 3 of 4 | 2 of 2 |
| Only small talk: named nothing | 4 of 4 | 2 of 2 |

- The one extra was the agent's yes to a rule, counted as a promise. With an earlier wording of the instruction that happened in 4 of 4 runs.
- These days are short, with 18 entries, and everything is said plainly. Long and messy days were not tried.

Does the agent need the help? In a normal session, hardly. When a decision, a failure or a promise came up in passing, Haiku 5.5 wrote it down in 12 of 12 runs, and also in 12 of 12 with the closing question (`on_record`) and the list of open promises (`promises`) switched off. The job is meant for sessions that never reach their end.

## A second reader

`second_look` on short pieces and on real work, the code of this runtime's side jobs, checks, outcomes and projects. Opus 5.6 at high effort.

| Read | Found |
|---|---|
| 8 short pieces with one planted mistake, 4 without any | 8 of 8. Rereading without a second reader: also 8 of 8 |
| Checks, outcomes and projects, first pass | 10 faults |
| The same after the fixes | 10 more |
| Side jobs, first pass | 11 faults |
| The same after the fixes | 9 more |
| Third pass | 8 more |
| Fourth pass | 7 more |
| The lasting records, two sessions with half each | 28 faults |
| The same after the fixes, in two halves again | 22 more |
| What the fixes had added | 16 more |
| After those fixes too | 9 more |

- On short work a second reader gains nothing over rereading.
- On real work it found what the author and the tests had missed: two ways out of a side job's folder, and a saved prediction that was lost. Each fault was checked against the code before it was fixed.
- There is no natural end. Every pass found about as many as the one before, and the worst fault came up in the third one over side jobs. Plan several for code that guards something, and look at how serious the findings are, not at how many.
- A pass took three to five minutes and 330,000 to 440,000 tokens, most of them read from files.
- Nobody measured what the author would have found in the same time.

## Skills

A monthly bill from meter readings, corrected once by the person it is for, then due again a month later.

| | Kept a skill, advised | Not advised | Next bill right, advised | Not advised |
|---|---|---|---|---|
| Opus 5.6, first day | 3 of 3 | 0 of 3 | 3 of 3 | 3 of 3 |
| Opus 5.6, after a month | 5 of 5 | 5 of 5 | 5 of 5 | 5 of 5 |
| Haiku 5.5, first day | 4 of 6 | 0 of 6 | 6 of 6 | 6 of 6 |
| Haiku 5.5, after a month | 5 of 5 | 0 of 5 | 5 of 5 | 4 of 5 |

- The one wrong bill had no skill behind it, and the old rules were gone.
- The second time took about as many turns with a skill as without.
- A one-off job was never turned into a skill (3 of 3).
- The weekly skill miner, run on a real month of 826 runs, drafted three skills. The records confirmed all three. That took 79 turns, about $4.

## Long-run use

- **First agent:** 6,896 runs on 117 of 118 days since September 2026, across five Claude models.
- **Second agent:** on Gemini through the Antigravity CLI, since November 2026.

Both run their own version of this design, not this repository. About a third of the code here is shared with the first.

## Not measured yet

- A switch between makers, such as Claude to Gemini.
- A large, messy, year-old memory in an exam.
- Whether months of work get easier with skills.
- Any engine beyond `claude_code` and `agy` with a real model.
- A whole agent on macOS.
- Whether project records and predictions help over months.
