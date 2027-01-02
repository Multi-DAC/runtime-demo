# Skills

A skill is a folder with a `SKILL.md` that says when to use it and how the work is done, plus scripts for the repetitive parts. The format is the open one from [agentskills.io](https://agentskills.io), so skills move between programs.

## How the agent gets them

1. **From fresh work.** When something took several tries or came up a third time, the agent saves it with `keep_skill`. The last run of each day asks again.
2. **From a month of work.** Once a week a background job reads the last thirty days in brief and drafts up to three skills from what kept coming back.
3. **With a decision.** Drafts wait in `tools/skill-drafts/` until the agent or you accept them.

## What keeps them useful

| Research says | So the runtime |
|---|---|
| Skills written before the work make results 8 to 11 points worse; human-written ones gain 17 ([SkillsBench](https://arxiv.org/abs/2602.12670)) | Asks when it was done and how it went, and refuses a plan |
| Skills learned from finished work and then patched beat human-written ones ([SkillEvolver](https://arxiv.org/abs/2605.10500)) | Never rewrites a skill; sends the agent to fix the wrong line |
| Skills from a single case often don't transfer ([2606.23127](https://arxiv.org/abs/2606.23127)) | Requires three dated examples per draft and checks each in the records |
| Most failing skills were never opened (SkillsBench) | Checks the description first and counts which skills are opened |
| Long lists and long texts hurt | Asks for cleanup past 40 skills and refuses text over 20,000 characters |
| Better models outgrow some skills ([2610.32322](https://arxiv.org/abs/2610.32322)) | Lets you test any skill with and without |

Credentials in a skill are refused.

## Manage them

The web page lists skills in use, how often each was opened in thirty days, drafts, and retired ones. Retiring a skill moves it to `tools/skills-aside/`; nothing is deleted. When you change engines, skills move to the folder that the new one reads.

## Test one

Add two or three cases as `trial.json` next to the skill, in the form of `config/trials.json`.

```bash
python scripts/trial.py --skill weekly-report         # Cost estimate
python scripts/trial.py --skill weekly-report --yes   # Each case with and without, three times
```

Opus 5.6 mostly saves skills on its own; Haiku 5.5 needs the advice. See [Benchmarks](BENCHMARKS.md#skills).
