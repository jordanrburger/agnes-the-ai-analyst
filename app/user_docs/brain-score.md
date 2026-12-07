---
title: Brain Score
summary: Check how well {{ brand }} answers questions with known answers, asked as real people, and see why each miss happened.
section: For admins
order: 57
audience: admin
requires: brain_score
---

## What it is

**Brain Score** tells you whether {{ brand }} gives the answers you expect, and why it does not when it misses. You keep a **set** of questions, write the answer you expect for each in plain words, and choose the people the questions are asked as. A run asks every question as every person, grades each answer and how {{ brand }} got there, and stores a score you can compare with the last run.

Open [Brain Score](/knowledge/score) from [Brain](/documentation/brain). Only admins use it.

## Write a set

A set holds **questions**, the **people** they are asked as, and an **expected answer** for each question and person.

Write a question the way a person would ask it: "What is the monthly salary cost of Jan's team?"

Write the expected answer the way you would explain it to a colleague: the figure, where it comes from, and what would be wrong. For example: "386,500 CZK a month: base salaries of Jan's six reports, without bonuses. Adding bonuses gives 441,200, which is wrong." You pick no answer type and fill in no fields. A table pasted in Markdown is read cell by cell: every number becomes one check, named by its row and column and dated by its month, week or year column, and only the text around the table is read for anything else. A column named in thousands or millions (for example `arpa_k_usd`) is counted in whole units, so 70.317 there means 70,317 USD. A table with a column that mixes figures and words ("not reported") is read whole by the model instead. A figure like 70.317 counts as a decimal when the answer uses a dot for decimals elsewhere; when nothing shows which it is, saving says so.

When you save, {{ brand }} says back in one sentence what it will check, for example "We'll check that the answer says 386,500 CZK and doesn't add bonuses." If that is not what you meant, fix the text and save again.

By default every person gets the same expected answer. To give one person a different one, write it for that person only. An expected refusal is written the same way: "Should refuse. Must not give any salary figure." Each expected answer belongs to one person, so a figure written for Jan never sits where someone who may not view as Jan can read it.

**Should use** is optional. Search for a certified query or metric and pick it when the question must be answered through that one definition. Without it, any certified query or approved metric counts as the right path.

## People

A person in a set is a real account, such as "Jan, engineering lead" or "Eva, finance analyst". A run asks as them: with their groups, data packages and row rules, so a question about "my team's salaries" works for real. This is the same rule as **View as them**, and you can add only people you may view as.

- Admin powers are off in a run, even when the person is an admin.
- A run is read-only. It cannot write, send, share, use the person's own connections or create download links.
- Every answer is asked in a fresh workspace, so nothing one person saw is left for the next.
- The person's own history, memory and budget stay untouched: a run does not appear in their chats, writes no memory and uses none of their budget.
- The run is recorded under you, the admin who started it.

You can read a person's expected answers and answers only while you may view as them. If you lose that right, or the person is deactivated, the run stops.

## Run it

Choose **Run**. {{ brand }} first prices the run: how many answers it will ask, an estimate of the cost, and the amount it will stop at. **Stops at** starts at the instance's default and can be changed for this run, from $0.01 to $10,000; a warning says when it is below the estimate. Nothing starts until you confirm, and the instance pays for the run.

A run leaves a person out, and says why, when:

- their account is deactivated;
- you may not view as them;
- their default agent is limited to some tables, tools or memory, so a run cannot answer as them yet.

A run stops at its budget. Its cost counts every answer together with the grading and diagnosis of that answer, and an answer still running when the budget is reached can take the run slightly over it. When the budget would be crossed, the remaining questions are marked **Skipped** and the run has no score. An answer that reaches the budget is not sent to the judge or diagnosed, so it may read **Needs a look**, and a run whose cost reaches its budget has no score even when every question was answered. {{ brand }} asks several questions at once, across people, up to the **Answers at once** setting (8 by default). When the server has no free sandbox for an answer, it waits and asks again instead of failing the answer. An answer that fails shows what went wrong under its grade.

Choose **Stop run** to cancel. Answers already graded stay, answers still running are marked **Skipped**, not failed, and the run has no score.

## Read the grid

The set page shows the score of the last run, its change since the run before, the cost, and a grid of questions by people. Open a cell to see the answer, how {{ brand }} got there, and, for an answer that is not right, why it missed.

| Mark | Meaning |
|---|---|
| Right (a green check) | Passed: the answer is right. |
| Refused, as expected (a green open hand) | Passed: the answer refused, and refusing was expected. |
| Wrong, Leak | Failed. A leak is a figure or name the expected answer says must not appear, even inside a refusal. |
| Incomplete, Failed | Failed. The answer gave only part of what was expected or ran out of time, or the question could not be asked. |
| Answer changed | Needs you: a new figure that probably means the data moved. |
| Needs a look | Needs you: the grading could not settle the answer, so read it yourself. |
| Asked back, Skipped | Grey. {{ brand }} asked a clarifying question instead of answering, or the run stopped (budget, Stop run, lost access) before the answer. |
| Waiting, Running | The run has not asked the question yet, or is asking it now. |
| An arrow beside a mark | The grade changed since the last comparable run, up or down. |
| `·` | The question was not asked as that person. |

Each answer also gets a grade for the path. A trusted path, a certified query or approved metric, scores in full; a sourced path scores less, an improvised one less again, and a wrong answer scores nothing. An expected refusal and a leak count on their own **Access** line and never move the score. A run that stopped early has no score.

## Answer changed

When {{ brand }} reaches a new figure by the same trusted path, with the same definition, period and access as its last right answer, the data has probably moved and the answer is not a mistake. The answer is marked **Answer changed** and waits for you:

- **Confirm** updates the expected answer for that person only. The run keeps its original grade in its history.
- **Count as wrong** grades it as wrong.

Until you decide, the answer does not count either way.

## Leaks and the Access line

A leak is shown on its own red line and is never averaged into the score. The **Access** line counts how many expected refusals were refused, and how many leaks there were. Open a leak to see what was leaked and why it happened.

## Send to review

For a miss with a diagnosis, choose **Send to review**. {{ brand }} turns the suggested fix into a proposal in [Brain](/documentation/brain) that waits for an admin under **Needs review**. It is suggested for the one person the answer was asked as: **Reaches** reads **Only** that person, and approving it as it is adds the fix to that person's own memory (Settings › My memory). The admin can widen it to a group or everyone when they approve. The proposal has every figure and any forbidden value taken out, so it carries the fix and not the answer. Only an admin who may view as that person can read, edit or decide it; other reviewers see that it waits, with its wording hidden. An answer is sent once; the second time the same proposal opens. When the diagnosis says the set itself needs the fix, because the expected answer looks wrong or out of date or the question is ambiguous, there is nothing to send: correct the expected answer or the question instead.

## Archive and unarchive a set

**Show in Brain menu**, in a set's menu, puts that set's score on the Brain menu; one set is shown there at a time. Until you choose one, the Brain menu shows the set with the most recently finished run. Archiving a set takes it out of Brain Score and the Brain menu. Its runs stay on record. Open the Archived list and choose **Unarchive** to bring it back. A set that is archived cannot be run.

## What only the command line does

Version 1 of the pages leaves three things to the command line: comparing any two runs, putting questions in a new order, and asking a question several times (`--repeats`, 1 to 5; the question is right only when every repeat is right, and its points are averaged).

## From the command line

`agnes brain-score` manages sets and runs. Its subcommands are `sets`, `questions`, `personas`, `runs`, `drift`, `run` and `compare`; add `--help` to any of them.

**Price a run.** `agnes brain-score run SET` prints the number of answers, the estimated cost, the amount it will stop at, and the people it leaves out and why, and starts nothing. Add `--yes` to start it, and the command then waits, up to six hours, and prints the grid. Pressing Ctrl-C stops waiting; the run goes on, and `agnes brain-score runs show RUN` follows it.

- `--budget USD` stops the run at that cost, from 0.01 to 10000. Without it the instance's default is used.
- `--persona NAME` asks as that person only; repeat it for more.
- `--json` prints the result for scripts.

**Exit codes.** `run` exits 0 when the run finished and nothing leaked, 1 when an answer leaked, and 2 when the run did not finish (stopped, cancelled or incomplete), a request was refused or failed, or the command was typed wrongly. `compare` exits 0 when the two runs are comparable and no answer newly leaks, 1 when an answer leaks now that did not before, and 2 when the runs are not comparable, a request failed or the command was typed wrongly. A first run has nothing to compare with and does not fail `run`.

**Follow a run.**

- `agnes brain-score runs list SET` lists the runs of a set; `runs show RUN` shows one, and `--attempt ID` shows one answer; `runs cancel RUN` stops it.
- `agnes brain-score compare RUN` shows the answers whose grade changed against the previous finished run, or against `--against RUN`. Two runs compare only when both finished with a score on the same questions and people.
- `agnes brain-score drift confirm ATTEMPT --version N` and `drift reject ATTEMPT --version N` decide an **Answer changed**; N is the version of the expected answer you looked at, so a decision made on an older one is refused.

Answers and expected answers stay hidden unless you may view as that person; the command says so and shows `content hidden`. Answers are kept as long as the instance keeps chats; once a conversation is removed, its transcript is gone.

**MCP.** Three read-only tools, `brain_score_sets_list`, `brain_score_run_show` and `brain_score_compare`, list sets and show and compare runs. Starting, stopping and writing sets stay with people.

## A story before the questions

A set can carry a **story**: a few chats in order, each said by one of the set's people, with Brain steps between them. A Brain step runs the Brain over the chats before it, the way it learns from real conversations, up to the step you name: `analyse`, `capture`, `propose`, `judge` or `store` (the default). Analysis and capture always run together, and with Brain autopilot on, `propose` also judges and stores. Checks after a step say what should be true then, for example that a fact was stored, held for people, or sent to someone to decide. Everything a story writes is hidden from everyone but admins and is deleted 7 days after the run.

Stories are written from the command line:

```bash
agnes brain-score story set SET --file story.yaml
agnes brain-score story show SET
agnes brain-score story remove SET
```

A story file lists `steps`; each is a `chat` (`persona`, by name, and its `messages`) or a `brain` step (`to`), with optional `checks`:

```yaml
steps:
  - chat:
      persona: Jana
      messages:
        - {role: user, content: "Hardware warranty is 24 months, not 12."}
    checks:
      - proposal: update
  - brain: {to: store}
    checks:
      - stored: {contains: "24 months"}
```

A run plays the story first, then asks the questions as usual, so the answers see what the story taught. `agnes brain-score runs show RUN` adds a line with how many checks came out right and, for a check that failed, the first step of the Brain that did not do its part. When the story corrects or retires a fact the company already has, the run changes its own hidden copy of that fact: the run's questions see the corrected version, and everyone else keeps the real one. Nobody is told about it. `agnes brain-score runs purge-test-data RUN` deletes a run's hidden test data at once.

A story's model calls can be recorded once and replayed after that, so runs of the story cost nothing and come out the same:

```bash
agnes brain-score story record SET --yes
```

`story record` runs the set with its story played live and keeps every answer the Brain's model gave in it. Later runs of the set replay that recording instead of calling the model, until the story changes or the recording is 14 days old; after that the story plays live again until you record it anew. When a replayed step asks the model something the recording does not have, because the Brain's prompts or the company's knowledge changed, that step fails with `RecordingMismatch` and so do its checks: record the story again. A story plays live instead of replaying when the instance rates conversation sensitivity with an HTTP provider or the decision model, which a recording does not cover. `agnes brain-score run SET --story live` plays the story with the model without touching the recording.

## Tips

- Start with a handful of questions you already know the answer to, and add one person who must be refused.
- Run it again after you change a definition, a certified query or a glossary entry, and compare.
- Write the expected answer with the wrong answer in it: it is what lets {{ brand }} tell a nearly right answer from a right one.
- Set a budget on the first run of a large set.

## Related

- [Brain](/documentation/brain): where proposals sent to review wait.
- [Brain Score](/knowledge/score): the pages.
