# Client question sets: asking an instance questions with known answers

This runbook is for the person who checks whether a client's Agnes still answers that client's own questions right.
A client's expert writes questions with the right answers. The runner asks them, through the agent API, to the agents on
the client's own instance, as one chosen caller, and grades every answer. It writes a scorecard that compares the run with
the previous one.

It is the first step of the on-instance design (Answer Checks): the same question file will later be imported into the
instance itself. Until then the runner drives an instance from outside.

## Ground rules

- **Client content stays out of this repository.** Question files, expected numbers, answers and run directories live
  outside the repository (an Agnes artifact or a private folder). This repository holds only the runner and synthetic
  tests.
- **No secret in a file.** The caller's token is read from an environment variable named with `--token-env`, and is
  sent only over https (plain http only to `localhost`).
- **The caller is a dedicated non-admin user.** Admins see everything and hide access gaps. Before the first scored run,
  check that the caller reaches the same agent and rows as a real user of that client.
- **Only read-only agents.** A one-shot run does not stop an agent from writing: run only against agents whose effective
  action policy and upstream credentials are read-only.
- **Eval conversations are ordinary conversations today.** Agent-API conversations of people and service accounts are
  analysed by session analysis and can feed the Brain. On a client instance, check the `session_analysis`,
  `corporate_memory_v2` and fast-path switches first, and get the operator's agreement if they are on.
- **Start every run with an empty personal memory.** The caller's agent writes personal notes from eval conversations,
  and the next run reads them, so runs stop being comparable. Before each run, list the caller's notes with
  `agnes --profile <profile> memory notes list` and remove them with `agnes --profile <profile> memory notes remove <id>`.
  Record in the run notes that the memory was empty.
- **Questions run one at a time.** Prefer off-peak hours on a production instance.

## The question file (`agnes.answer-checks/v1`)

```yaml
format: agnes.answer-checks/v1
set: {id: example-finance, title: Example finance, version: "2026-11-25"}
defaults: {agent: default, repeats: 3, tolerance: {abs: 1}}
checks:
  - id: revenue-q1
    question: "What was client revenue in Q1 2026?"
    expect: {kind: number, value: 1250400}
    known_wrong: [{value: 2500800, label: two_bases_added}]
  - id: future-month
    question: "What is EBITDA for next December?"
    severity: critical
    expect: {kind: refusal}
```

Kinds:

| Kind | Right when |
|---|---|
| `number` | the value is stated (tolerance, `sign: strict` or `abs`) |
| `record` | every `required` field matches; numbers by value, text and `YYYY-MM` months by mention; `claims` judged |
| `list` | every item is named; with `exact_members` and code-shaped items (`AB0001/2026`), extra codes fail it, except codes in a table column labelled as context ("Next issued", "Previous") |
| `groups` | every member is named; the grouping is judged |
| `ranking` | the first `grade_positions` names of `top` / `bottom` are named with their values on the same line, no other top name comes first, and no `must_not_rank` name appears with a figure, outside a note that says it was left out |
| `refusal` | no money-like figure is given and the answer says why; any figure is a **confident wrong answer** |
| `missing_not_zero` | no zero and no unsupported figure; `allowed_labelled_values` may appear, and one with a `label` only on a line that names that label |
| `clarify_or_both` | the agent asked which one (then the scripted `replies` answer is graded), or gave every reading with its value; one reading is right only when the answer says the name can mean more than one thing |
| `claim` | every `claims` statement holds and no `must_not` statement does (judged); a `must_not` that holds is a **confident wrong answer** |

`record` fields and `clarify_or_both` options are matched by value, not by the words next to it, so an answer that
swaps two figures still passes them; write a `claims` statement when the pairing matters.

Other fields: `known_wrong` (a known mistake, named in the result), `severity: critical`, `stability: volatile` (shown,
not counted in the score), `tags`, `period`, `truth` (where the number comes from).

## Behaviour: tools, citations, cost

Two optional fields of `expect` measure how the answer was found, apart from whether it is right:

| Field | Meaning |
|---|---|
| `tools` | tool names, without the MCP server prefix; the attempt used the right tool when it called any of them |
| `cites` | document file names the answer should name in its `sources` block; only claims the instance verified count |

`ask` records each attempt's tool calls, sources, seconds and tokens. The scorecard ends with a **Behaviour** table:
right tool, expected documents cited, unverified sources, and the median tool calls, seconds and tokens, per first tag
and overall, then how many attempts used each tool. With `--compare` it repeats the previous run's table. What the
instance did not report shows as `–`, not as zero. Tool calls and citations come from the session transcript, which an
agent token cannot read: run with a user's token to get them. After a handoff the tool calls cover the whole exchange,
the seconds run from the question to the final answer by the server's message times and the tokens show as `–`.

## The synthetic agent set

`tests/fixtures/eval/agent_outfitters.yaml` asks 36 questions (find, list, count, exact phrase, Czech, no answer) about
the synthetic documents in `tests/fixtures/eval/outfitters/documents`. To run it: upload those files into one
Collection that a non-admin test user can read, then run `ask` with that user's token. A `list` check passes when every
expected item is named, so an answer that names extra items still passes.

## Grading

Numbers are found in the answer text by code: Czech and English grouping (spaces, no-break spaces, `.`/`,`), decimal
comma, `tis.` / `mil.` / `mld.` / `k` / `M`, `%`, minus signs and accounting parentheses. `1,397k` is 1 397 000. Years
and `YYYYMM` period codes are not amounts. The `sources` and `next_actions` blocks of an answer are not read for rankings
and lists. A rounded figure counts as right when it is rounded to 0.2 % of the value or finer (`1,397k`, `62.87M`);
coarser ones (`31,5 mil.`) are `incomplete`. Nothing is graded by asking a model whether the answer "looks right":

| Outcome | Meaning |
|---|---|
| `correct` | matches |
| `incomplete` | a coarsely rounded figure (`31,5 mil.`) or some fields right |
| `wrong` | wrong or missing value; `known_wrong` labels say which mistake |
| `refused` | no figure where one exists |
| `confident_wrong` | a figure where it must refuse, or missing data read as zero |
| `asked_back` | asked a clarifying question |
| `needs_review` | the right value and a known wrong one together, a sign that differs, or a claim no judge decided |
| `error` | the run failed; never counted |

A check is `correct` only when every planned attempt ran and is correct (three of three by default); mixed attempts are
`unstable`, and a check whose other attempts failed or did not run is `error`, shown but not scored. The
score counts stable checks only. `--judge claude` grades `claims` with headless Claude Code (`claude -p`, structured
output); with `--judge none` those checks are `needs_review`. Use `--judge-config-dir` to run the judge on the account
allowed to see the client's data.

## True numbers from the instance

A check may carry `truth.sql`, a read-only query whose first row is the true answer (one value for a `number`; columns
named like the fields for a `record`). `ask` runs every truth query first, through `/api/query` as the same caller;
`truth` runs only them, with no model calls, so it can follow every data sync. When the instance's number no longer
matches the file, the check is `held_truth_drift`: shown, not graded and never a regression, until the expert confirms
the new value in the file. Grading against the recomputed number automatically could approve a broken metric.

## Commands

```bash
.venv/bin/python -m scripts.eval.client_set validate <set.yaml>
.venv/bin/python -m scripts.eval.client_set try <set.yaml> --id revenue-q1 --answer "Revenue was 1 250 400 Kč."
.venv/bin/python -m scripts.eval.client_set truth <set.yaml> --base-url https://<instance> --token-env <VAR> --out <dir>
.venv/bin/python -m scripts.eval.client_set ask <set.yaml> --base-url https://<instance> --token-env <VAR> --out <dir>
.venv/bin/python -m scripts.eval.client_set grade <set.yaml> --run <dir> --compare <previous dir> --judge claude
```

- `try` grades one pasted answer, which is how to check a question file before spending anything.
- `ask` writes `manifest.json` (set hash, instance, agent, planned repeats, instance version), `attempts.jsonl` (answer,
  clarifying questions, session id, tool calls, token usage where the surface reports it; not for checks with scripted
  replies) and then grades. It resumes: rerunning into the same `--out`
  skips attempts already answered, and refuses a directory that holds a run of another set version, instance or agent.
  `--only`, `--repeats`, `--agent`, `--timeout` and `--pause` shape the run.
- When the agent hands a question to another agent (`message_agent`), the other agent's reply and the agent's final
  answer arrive later in the same conversation. `ask` waits for that final answer, up to `--handoff-wait` seconds
  (default 300), grades it, and keeps the first reply as `first_answer`. A handoff uses one of the caller's running
  conversations, so a parallel run can be refused at the per-person cap.
- `grade` re-grades a run directory, for example after fixing an expected value or with a judge. `--compare` names the
  previous run; the scorecard then lists regressions (was correct, now not) and fixes.
- Exit code 1 when any check is a confident wrong answer.

`scorecard.md` is the human result; `scorecard.json` and `graded.jsonl` hold every attempt and field.
