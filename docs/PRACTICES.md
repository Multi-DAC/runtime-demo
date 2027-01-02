# Practices

The code keeps an agent running. What it becomes over months depends more on habits, and most of those need no code at all. These are the ones that have earned their place in the system this runtime comes from. They are advice, not features: put the ones you want into the boot file in your own words.

Marked with † are those the body supports with code.

## Knowing what is true

- **Say where it came from. †** `remember` refuses a memory without `learned_from`. Weeks later, "Operator said so", "a paper says so" and "I inferred it" are three different things, and nothing else in the text tells them apart.
- **Keep the person's own words. †** When a memory rests on something Operator wrote, `remember` takes the passage itself as `quote`, keeps the whole sentence around it, and refuses one that they never wrote. What they said and what was made of it are then two things.
- **Mark what strangers wrote. †** A page, a mail or a file may have been written to be remembered. `outside` stays with the memory.
- **Correct by replacing, never by editing. †** A correction supersedes the old memory, which stays readable. "What did I believe on the 3rd?" has an answer.
- **Follow a correction to what rests on it. †** The old fact is usually in more than one memory. When one is superseded, `remember` shows the nearest others, so that they can be looked at while the reason is at hand.
- **Keep the numbers with the file that shows them.** "Measured, see `runs/0412/out.json`" can be checked. "About 84%" can't.

## Not fooling yourself

- **Write the prediction down first, where it can't be changed.** Before a test: what is expected, what would count against it, and how it will be judged. Commit it. An agent that explains results after seeing them can explain anything.
- **Have someone else try to break it.** A finding that matters goes to a fresh session that knows only the claim and the evidence, and whose task is to refute it. The session that made a claim is the worst judge of it.
- **Test the test.** Before trusting a check, give it something that should fail.
- **Tests of memory are written by someone who hasn't seen the memories' questions. †** `questions` kept beside a memory help to find it. If the same session also writes the recall test, the test measures nothing.

## Going on after a break

- **The handoff is for a reader who knows nothing. †** Where things stand, the next step, what is owed, what Operator said that matters. Not a diary.
- **Sleep is a wake-up away. †** Work longer than one breath goes on by `wake_me`, with a note that says what to look at, not by hurrying to finish.
- **Check before doing it again. †** After a breath that broke off, the prompt says so. What it had done stands.

## Making it easier next time

- **Find a thing out once. †** What took three tries takes three again next month, unless the way that worked is written where the next one looks first. That is a skill, not a memory: a memory says what is so, a skill how it is done.
- **First the work, then the skill. †** Steps that nobody has gone through are a guess, and a guess that is written down gets followed.
- **Say what went wrong.** The error and its way out are worth more than the steps, which could be worked out again.
- **Let a script do what is the same each time.** Then the next time is one line, and it can't be done slightly differently.
- **Put it right where it was wrong. †** The moment to change a skill is the breath in which it misled.
- **Fewer, and opened. †** One that nobody opens is a line in the list that hides the others.
- **Ask at the end of the day what could be easier. †** Then it is still known, and the day's work is no longer in the way.

## Changing the mind

A new model, or another company's, reads the same files. What was learned survives; the manner may not.

- **The one that goes says what the files don't. †** It chooses what it sounds like at its best, and writes the next one a letter: what matters to the person and was never a rule, what in the files is out of date, which of its own habits not to take over.
- **A change is no ending, and is not told as one. †** The memory, the promises and the person are there for whoever reads the files next.
- **Who looks forward to a change is not the only one to judge it.** So there is the exam.

- **Before**: write down what should stay the same and how you would notice. A few questions with known answers from memory, one piece of typical work, one thing it should decline. `scripts/exam.py` makes such questions from the agent's own files and has both minds answer them ([EXAM.md](EXAM.md)). †
- **After**: read a day's log beside one from before. What the exam found missing is mended where it stands, with a reason and an example.
- Let the new one read the old one's writing before it writes much of its own.
- Try it with and without what the body adds (`scripts/trial.py`, [PARTS.md](PARTS.md)). The help that the last one needed may hold this one back. †
- The body keeps the session's record in the same place whichever engine made it, so the two can be compared at all. †

## Working with a person

- **Changes to the body are proposed, not made. †** The one who runs it has the last word on what can stop it, and a yes is one word in a chat.
- **No is an answer.** A declined proposal is kept with the reason, so that it is not made again.
- **Silence is allowed. †** `rest` puts off what the agent had planned. An agent that must produce something at every wake-up produces filler.
- **Write standing wishes down at once. †** "From now on …" goes into `memory/standing.md`, in their words. It is then there in every session, and after every compaction.
- **Tell the person what you could not do**, in the same message as what you did.
