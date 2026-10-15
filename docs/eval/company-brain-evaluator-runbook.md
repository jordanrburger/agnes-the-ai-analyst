# Company-brain evaluator: running a round on an instance

This runbook is for the operator who runs one round of the company-brain evaluator on `<instance>`. It covers
sampling the held-out questions, writing the anchors, locking the protocol and preparing the run. The design is
[`docs/superpowers/specs/2026-10-14-company-brain-evaluator-design.md`](../superpowers/specs/2026-10-14-company-brain-evaluator-design.md).
The build plan is
[`docs/superpowers/plans/2026-10-14-company-brain-evaluator-tests-a-b.md`](../superpowers/plans/2026-10-14-company-brain-evaluator-tests-a-b.md).

Every command runs from a checkout of this repository with its virtualenv active. The operator runs each one with
their own credentials.

## Ground rules

- **Customer content never lands in this repository.** That covers the sampled questions, the pool, the sampling log,
  the anchors, the lock, the run config and the run records. All of it lives in the private engagement repository,
  written here as `<private>`. Every command takes these paths as arguments.
- **No secret goes into a file**, in either repository. A token lives in the operator's shell as an environment
  variable. Configs and commands name only the variable.
- **No paid run starts without spend approval.** The answer and judge commands go to the brain coordinator first,
  with their estimate and run count. The steps up to and including the lock cost nothing.

## Layout in the private repository

```
<private>/
├── heldout/
│   ├── pool.yaml            # run_eval sample; you label each entry's stratum
│   ├── sampling_log.json    # run_eval sample
│   ├── questions.yaml       # run_eval draw
│   ├── draw_log.json        # run_eval draw
│   └── forms/<id>.yaml      # run_eval draw; you fill in the anchors
├── protocol/
│   ├── rubric.yaml
│   ├── judge_prompt.md
│   └── seed_pack.md
├── lock_draft.yaml
├── protocol.lock            # run_eval lock
├── run_config.yaml
└── runs/                    # run records
```

## 1. Record the ontology freeze date

The freeze date `D` is the date of the last commit that changed the ontology the instance serves. Read it from the
ontology's history in `<private>`:

```bash
git -C <private> log -1 --format=%cs -- <path to the ontology>
```

Only questions asked after `D` count, so a question asked on `D` itself is excluded. The sampler and the lock both
take `D` from this step.

## 2. Sample the candidate pool

You need an admin personal access token for `<instance>`. Mint it while signed in as yourself, and keep it only in
your shell:

```bash
export AGNES_ADMIN_TOKEN=$(agnes auth token create --name eval-sampler --ttl 7d --raw)
```

Then read every chat session started after `D`:

```bash
python -m scripts.eval.run_eval sample \
  --base-url https://<instance> \
  --token-env AGNES_ADMIN_TOKEN \
  --after <D> \
  --exclude tests/fixtures/eval/workbook_v0_2/prompts.yaml \
  --exclude <private>/sandbox_questions.yaml \
  --exclude <private>/tuning_questions.yaml \
  --exclude-user <eval principal persona email> \
  --exclude-user <eval associate persona email> \
  --out <private>/heldout
```

- `--exclude` takes every question set the ontology or the agent prompts were tuned on, one flag per file. Each file
  is a YAML list of strings, or of mappings with a `prompt`, `question` or `text` key, or a mapping holding one such
  list.
- `--exclude-user` names every account the harness or a benchmark runs as, so the sampler never picks up its own
  traffic.
- The sampler reads each session's first user question. It drops questions asked on or before `D`, questions under
  four words, follow-ups such as "and for last year?", questions within 0.6 word-overlap similarity of an excluded
  question, and near-duplicates of a question already kept.
- `sampling_log.json` records the instance, `D`, each exclusion file with its sha256, how many sessions were read,
  and how many were dropped at each filter. `unreadable` lists sessions whose transcript could not be read. The
  sessions list stops at offset 50 000. When a window holds more sessions than that, the log records
  `list_truncated_at` and the command prints a warning.
- The sampler refuses to overwrite an existing `pool.yaml`, because that file holds your labels. Pass `--force` only
  to start the pool over.

## 3. Label the pool

Open `<private>/heldout/pool.yaml` and set each entry's `stratum` from the question text alone. Do not open the
original session.

| `stratum` | Meaning |
|---|---|
| `graph-shaped` | multi-hop, aggregation over entities, entity resolution, precedent joins |
| `lookup` | the answer sits in one document or one table |
| `exclude` | the answer needs data the instance does not hold, or the question is a near miss you drop by hand |
| `probe` | one of the six access probes for the Associate persona (same answer, correctly denied, partial answer with the withheld part named) |

Check `near_misses` in `sampling_log.json` by hand. It lists each kept question whose similarity to an excluded
question is between 0.4 and 0.6, together with that question. Label a real overlap `exclude`.

## 4. Draw the held-out set

```bash
python -m scripts.eval.run_eval draw \
  --pool <private>/heldout/pool.yaml \
  --seed 20261015 \
  --out <private>/heldout
```

The draw takes 30 questions with at least 12 per stratum (`--n` and `--min-per-stratum` change those numbers). The
same pool and seed always give the same draw. The verdict questions become `H01`–`H30`. The entries labelled `probe`
become `P01`… with the stratum `access-probe`. Entries labelled `exclude` are never drawn. The draw writes:

- `forms/<id>.yaml`: one blank anchor form per question;
- `questions.yaml`: the question list the run reads;
- `draw_log.json`: the seed, the strata counts and which session each id came from.

The draw refuses to overwrite existing forms, so filled-in anchors are never lost. Commit the `heldout/` directory to
`<private>`.

## 5. Write the anchors

Fill in each form before any arm runs. A form shows only the question; never look up the original session's answer.

```yaml
id: H07
stratum: graph-shaped
question: "<the question, verbatim>"
must_contain:
  - "<a fact or element a correct answer states>"
must_not_contain:
  - "<a plausible wrong answer, a fabrication, or something the asker may not see>"
notes: "<optional: an ambiguity a good answer names>"
```

Allow about five minutes per question. Every report names the anchor author.

## 6. Create the eval agent

Run these signed in to `<instance>` through the web sign-in, because agent management refuses a personal access token:

```bash
agnes agent create "Eval agent" --slug eval-agent --model <answer_model> --status ready
agnes agent scope set eval-agent --data-package <id> --collection <id> --memory-domain <id>
```

- `--model` is the lock's `answer_model`. The run fails when the agent answers on another model.
- The scope is the Principal persona's scope: the data packages, collections and memory domains a Principal user
  sees.
- Share the agent with a group that holds both persona users:
  `agnes admin grant create <eval personas group> agent <agent id>`. Get the id from `agnes agent show eval-agent --json`.
  Each persona's run is then narrowed to that persona's own grants.

## 7. Persona tokens

The persona tokens must be the persona users' own personal access tokens. An agent PAT (`agnes agent token`) will
not do: it cannot read the chat messages that A3r is built from. Sign in as each persona user and mint a token in
that shell:

```bash
export AGNES_EVAL_TOKEN_PRINCIPAL=$(agnes auth token create --name eval-principal --ttl 30d --raw)
export AGNES_EVAL_TOKEN_ASSOCIATE=$(agnes auth token create --name eval-associate --ttl 30d --raw)
```

Keep both only in your shell, and never write either one into a file in any repository.

The run also reads each A4 session's `llm_calls` rows to check the answer model and measure the spend, which needs
your own admin personal access token. Mint it signed in as yourself:

```bash
export AGNES_EVAL_ADMIN_TOKEN=$(agnes auth token create --name eval-admin --ttl 7d --raw)
```

The run config names it in `admin_token_env`. Like the persona tokens, it stays in your shell and never goes into a
file.

## 8. Lock the protocol

Write `<private>/lock_draft.yaml`. File paths are relative to the lock's directory:

```yaml
version: 1
round: R1
ontology_freeze_date: <D>
answer_model: <model id>
judge_model: <model id>
runs_per_question: 3
arms: [A4, A3r]
personas: {verdict: principal, probes: [principal, associate]}
thresholds:
  test_a: {bar: 10}
  test_b: {bar: 5}
  audit: {share: 0.2, within_points: 15, min_agreement: 0.8}
  bootstrap: {resamples: 10000, seed: 20261019}
files:
  questions: {path: heldout/questions.yaml}
  anchors: {path: heldout/forms}
  sampling_log: {path: heldout/sampling_log.json}
  rubric: {path: protocol/rubric.yaml}
  judge_prompt: {path: protocol/judge_prompt.md}
  seed_pack: {path: protocol/seed_pack.md}
```

Check out the commit of this repository that the round will run from, then:

```bash
python -m scripts.eval.run_eval lock --spec <private>/lock_draft.yaml --out <private>/protocol.lock
```

The lock pins each file by sha256. For a directory, the hash covers every file in it. When the draft does not name a
`repo_commit`, the lock records this checkout's `HEAD`. Commit `protocol.lock` to `<private>` before the first run.
The command refuses to overwrite an existing lock. A changed protocol is a new version, locked again under a new
round, and the earlier round keeps its results under the earlier version.

`run_eval run` checks the lock before it builds anything. It exits with status 2, names the file and writes no record
when:

- any pinned file differs from the lock;
- the checkout is not at the lock's `repo_commit`, or its commit cannot be read;
- the run config sets a model other than `answer_model`.

The run takes the round, the arms, the runs per question, the answer model and the questions from the lock, never
from the run config. Verdict questions run as `personas.verdict` only. Access probes (`stratum: access-probe`) run as
every persona in `personas.probes`. Every record carries the lock's own sha256 in `raw.lock_sha256`.

## 9. Write the run config

`<private>/run_config.yaml` holds what the lock does not: where A4 runs, and which environment variable holds each
token.

```yaml
round: R1
arms: [A4]
output_dir: runs
arm_config:
  A4:
    surface: chat
    base_url: https://<instance>
    agent_slug: eval-agent
    timeout_s: 300
    personas: [principal, associate]
    persona_tokens:
      principal: AGNES_EVAL_TOKEN_PRINCIPAL
      associate: AGNES_EVAL_TOKEN_ASSOCIATE
    admin_token_env: AGNES_EVAL_ADMIN_TOKEN
  A4g-:
    agent_slug: eval-agent-nograph
```

- `admin_token_env` is required whenever the lock's arms include A4 or A4g-.
- `A4g-` is needed only when the lock's arms include it (Test B). It inherits every other key from `A4`, so it names
  only the second agent: the same owner, scope and model as `eval-agent`, with `graph_mode: none`. Before the round
  starts, the run reads both agents as the lock's verdict persona and refuses to start unless `eval-agent` has
  `graph_mode: all`, the second agent has `none`, and both pin the lock's `answer_model`.
- A3r needs no stanza. It answers with the lock's `answer_model`, reads `ANTHROPIC_API_KEY` (set `api_key_env` under
  `A3r` to use another variable), and runs after every A4 run of the round, from the tool results each A4 record kept.

## 10. Run, judge and decide (after spend approval)

```bash
python -m scripts.eval.run_eval run --config <private>/run_config.yaml --lock <private>/protocol.lock --max-usd <approved>
python -m scripts.eval.run_eval judge --lock <private>/protocol.lock --runs <private>/runs --max-usd <approved> \
  --provider anthropic --api-key-env <approved key variable>
python -m scripts.eval.run_eval audit-sheet --lock <private>/protocol.lock --runs <private>/runs --out <private>/audit.md
python -m scripts.eval.run_eval decide --lock <private>/protocol.lock --runs <private>/runs --audit <private>/audit.md
```

The brain coordinator approves the first two commands, with their estimates and run counts, before they run.

- **`--max-usd` is the round's total, not one invocation's.** Every settled cost is appended to
  `runs/<round>/spend.jsonl`. `run` counts the relay and answer entries already there, and `judge` the judge entries,
  so a resumed command never gets a fresh cap. Only one `run` or `judge` works on a round at a time. A second one exits with status 2 while
  the first holds `runs/<round>/.run_eval.lock`.
- **`decide` needs the lock's personas.** It refuses a lock without `personas.verdict`, and without `personas.probes`
  when the questions include access probes, because those two lists define the runs the round must have.
- **`run`** stops before any call that would take the spend past `--max-usd`, exits with status 3 and prints the
  command that resumes it. The resume command adds `--resume`, which skips every run whose record is already on disk
  without errors. A4 runs are checked against the answer model after the ledger's flush window (about 35 seconds after
  the last run of an arm). A run answered by another model is recorded as failed and is never scored.
- **Credentials are named, never guessed.** `judge` takes `--provider anthropic` with `--api-key-env`, or
  `--provider vertex` with `--vertex-project` and `--vertex-region` (the default region; a model listed in the instance's `ai.vertex.model_regions` uses its mapped region, with Google application-default
  credentials). It prints the resolved provider and model before its first call. `run` reads the Claude arms' key
  from `api_key_env` (default `ANTHROPIC_API_KEY`) and prints it the same way. When the named credential is missing,
  either command exits with status 2 naming it, before any call. Neither one falls back to another credential, such
  as an instance's Vertex configuration. Which key and budget a paid run uses is approved per run through the brain
  coordinator.
- **`judge`** grades every answer with the lock's `judge_model`, in a seeded random order across arms, and appends to
  `runs/<round>/judged.jsonl`. Re-running the same command resumes it and retries the answers left ungraded. It stops
  at `--max-usd` the same way `run` does.
- **`audit-sheet`** writes the blind sheet you grade by hand. It holds two kinds of answer:
  - a stratified 20% sample of the Principal runs, covering every arm, every stratum and at least one run of every
    question;
  - every A4 answer to an access probe, for every persona.

  It groups the answers by the persona that asked. When an arm has no usable answer in a stratum, it names the gap
  and exits with status 1. The arm behind each answer is kept in `audit.md.nonces.json`
  beside the sheet; keep that file away from whoever grades.
- **`decide`** prints Test A and, when the lock has A4g-, Test B. Each comes with:
  - its mean difference and 95% interval;
  - the number of questions, and how many were dropped for missing an arm;
  - its gates and the per-stratum differences;
  - the named next test when the result is inconclusive.

  It writes the same report to `runs/<round>/decision.json`. Your gate wins over the judge's on every answer you
  graded. A slot the lock expects (question × arm × persona × run) that was never run counts as ungraded, and any
  ungraded answer makes the round `incomplete`. Until every answer on the audit sheet has a gate and all seven scores,
  each verdict is `audit_missing`. A judge grade belongs to the answer it read: if a run is redone, `judge` grades
  the new answer again. If your scores agree with the judge's on fewer than 80% of
  the answers, every verdict is `inconclusive_judge`, unless you found a leak, which fails the gate whatever the
  agreement.
