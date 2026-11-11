# Memory benchmark — LoCoMo and LongMemEval on a local Agnes

The offline harness from `docs/superpowers/specs/2026-10-08-memory-benchmarks-design.md` (tracking: #3840). It
measures Agnes personal memory (Memory Notes) against the baselines every published memory number has to sit next to.
Everything runs on one laptop: no tunnel, no hosted sandbox, no shared instance, nothing published.

## Arms

| Arm | What the answerer is given |
|---|---|
| `a0` no memory | nothing |
| `a1` full context | the whole history, every session dated |
| `a2` raw-turn RAG | the 10 best-matching raw turns (BM25, lexical only), dated |
| `b1` Memory Notes, neutral relay | the `agnes_memory.md` a fresh session of that user receives, after every session was relayed to the user's default agent as one real web-chat turn, the bench user signed in with a password. It is read through the one session-memory selection both chat providers deliver (`app/chat/session_memory.py` `select_session_memory`), gates and budget included; a gate that refuses stops the run rather than scoring an empty notebook. Each note's `created_at` and `observed_at` are backdated to the date of the session that wrote it, so the date each note line shows matches the conversation, not the run |
| `b1i` Memory Notes, instructed relay | the same, each relay ending "Keep anything worth remembering about me." A diagnostic ceiling for the write path, never a headline |
| `b1e2e` end-to-end | the question asked to the same agent in a new signed-in web chat, its own model and tools, Past Conversation Search over that item's relayed chats included; reported beside the headline, never pooled with it |
| `b2` automatic capture | the same `agnes_memory.md`, read the same way with the same gates, after automatic capture wrote it: every session is replayed by the bench user signed in to web chat, with no instruction to save, then session analysis reads those conversations and saves notes under the user's Auto setting. LoCoMo only; see [B2](#b2-automatic-capture) |
| `b2e2e` end-to-end | the question asked to the same agent in a new signed-in web chat right after B2's capture, its own model and tools, so it reads B2's automatic notes and Past Conversation Search over that item's B2 conversations, one owner line per turn; LoCoMo only, needs `b2`, reported beside the headline, never pooled with it |

`a0`–`b2` share one pinned answerer (`claude-sonnet-5-5`) and prompt (`answer.py`), so they differ only in context.

Judges:
- **LongMemEval:** the official per-type prompts, verbatim (`xiaowu0162/LongMemEval@9e0b455f`).
- **LoCoMo, categories 1–4:** the official token F1 (`snap-research/locomo@3eb6f2c5`), plus the Mem0-paper J judge
  as reproduced in `getzep/zep-papers@4434662f`, plus a **Strict** column: the same answers judged with LongMemEval's
  "contains the correct answer" prompt. J is generous by design ("as long as it touches on the same topic"); the gap
  between the two columns shows how much of a score is leniency.
- **LoCoMo category 5 (adversarial):** scored separately with LongMemEval's abstention prompt, never in the headline.
- **Judge model:** `claude-opus-5-5`. The spec's `gpt-4o-2024-08-06` needs an OpenAI key, so pass `--judge-model` to
  change it.

## Tiers (`tiers.yaml`)

| Tier | LoCoMo | LongMemEval | End-to-end questions | Use |
|---|---|---|---|---|
| `regression` | `conv-26` (199 questions, 152 in the headline) | oracle variant, 5 per type with one abstention where the type has one (30 questions) | 25 per LoCoMo conversation, 1 per LongMemEval question | every memory milestone |
| `prepublication` | all 10 | `_s`, 5 per type | same | before a publication run |
| `publication` | all 10 | `_s`, all 500 | none | public numbers |
| `smoke` | — | oracle variant, 1 per type (6 questions) | 1 per question | checking a stack or harness change in about 15 minutes, a few dollars |
| `regression-locomo` | `conv-26` only, the LoCoMo half of `regression` | — | 25, as `regression` | the B2 bar (#4846): `--arms a1,b1i,b2,b2e2e`; notes plus search: `--arms a2,b2,b2e2e` |
| `dev` | the first 6 sessions of `conv-26`, 21 questions (up to 6 per category 1–4) | oracle variant, 10 answerable questions covering all six types | all 31 for `b1e2e`, the 21 LoCoMo ones for `b2e2e`, asked only when `--arms` names one | everyday development of memory code: under $10 a run, about 15–20 minutes |

## The dev tier

`dev` is for working on memory code between milestones. It is cheap and quick, and every run is comparable with the
one before it.

- **A frozen slice.** `dev_manifest.yaml` names every question, chosen once with seed 42 and committed. It covers:
  - LoCoMo: the first 6 sessions of `conv-26`, and only questions whose evidence lies in them, up to 6 per category;
  - LongMemEval: the oracle variant, the smallest-session items of each type.

  Every run asks exactly these 31 questions.
- **Cached baselines.** A0, A1 and A2 do not depend on Agnes's memory code. Their judged results are cached under
  `.bench-runs/baseline-cache/<key>/`, keyed on the manifest, the answerer and judge models, and the source of the
  answer, judge, retrieval, dataset and dev-slice modules. The first run pays for them; later runs reuse them. A change
  to any of those inputs makes a new key, so stale baselines are never reused. An arm is cached only once every
  question is answered and judged without an error, so a run stopped by the cap never caches a partial baseline.
- **Notebook arms only.** Each run ingests `b1` and `b1i` afresh into its own directory, `.bench-runs/dev/<UTC time>/`,
  and answers, judges and diagnoses only those arms.
- **A spend cap.** `--max-usd` defaults to 10. Before every relay, answer, judge and diagnosis call the harness checks
  what is already spent, what is in flight, and the next call's estimate (relay estimates are learnt from the
  measured cost). It refuses any call that would take the projected spend past the cap and exits with code 3 and the
  resume command, carrying the run's own arms and models, with `HIGHER_CAP` to replace by the new cap. The cap is on projected spend: a call that costs more
  than its estimate is only known after it finishes, so the run can end above the cap by that excess on the calls in
  flight, and it stops at the next call. The report's
  *Measured spend this run* line is taken from the ledger deltas and the priced harness calls, not from estimates.
- **The change against the previous dev run.** The report pairs this run's notebook-arm answers with the latest
  earlier dev run's, per dataset. It gives the change in points with a 95% bootstrap interval and n, and calls it
  noise unless the interval excludes zero. At 21 and 10 questions, only large moves clear that bar.

```bash
.venv/bin/python -m scripts.bench_memory all --tier dev
```

Measured from a clean shell on 2026-10-10 (fresh worktree, `env -i`, M-series MacBook):

| Run | Wall time | Measured spend |
|---|---|---|
| first run on a machine (pays for the A0/A1/A2 baselines) | 14.7 min | $8.85 ($6.44 instance-side, $2.41 harness-side) |
| every later run (baselines from the cache) | 11.5 min | $7.08 ($6.13 instance-side, $0.95 harness-side) |

`stack.sh up` adds about 5 minutes when the sandbox image and pnpm store are cached.

## B2: automatic capture

B2 measures the notes Agnes saves on its own, from what a person typed in web chat, when nobody asks it to remember
anything. It follows the unified-memory spec §12 (`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`)
and runs on LoCoMo only.

For each conversation (one LoCoMo item):
1. **Check the gates.** The harness turns capture on through `POST /api/admin/server-config`:
   - `features.personal_memory_capture`;
   - session analysis over the chat corpus;
   - corporate memory, with its checks' budget at 0.

   It then confirms in-process that capture would run for the bench user:
   - the switch and chat user memory are on;
   - corporate memory is on;
   - session analysis reads the chat corpus;
   - the user's memory setting is Auto.

   Any refusal stops the item.
2. **Relay through signed-in web chat.** The user signs in with a password, as a person does, so the conversations
   are typed by that person (origin `session`), the only kind automatic capture reads. B1 relays the same way, so
   B2 is ingested first: its capture jobs then never read a B1 conversation.
   - Each LoCoMo session is one web conversation, with one owner line per turn.
   - The partner's lines in between are quoted as `>` lines. The personal pass drops quoted lines, so only what the
     owner said is read.
   - The first turn opens with B1's header: who the partner is, and the date.
   - B1's single-turn relay cannot be reused here: each of its sessions is one paragraph over the personal pass's
     600-character limit, and nine of `conv-26`'s exceed its 4,000-character turn limit, so capture would read
     nothing.
   - Every turn is checked against the personal pass's own `typed_text` before it is sent; a turn whose owner line
     would be dropped stops the run.
3. **Let capture run.** `--b2-capture` picks how, and both modes run the same capture code: the session-facets and
   signals pass, the personal routing and the M9b check that applies a note under Auto. Captures are serialised across
   the pool.
   - **`inprocess` (the default).** As soon as a session is relayed, its chat is backdated to the LoCoMo session's date:
     every message keeps its spacing and the first lands on that date. The harness then reads each conversation back as
     the job does (`_chat_records`, `record_from_conversation`) and calls the job's own functions in this process:
     `extract_facets`, the facet row's upsert, and `capture_memory_signals`. It passes "arrived at" as now, the moment
     the harness hands the conversation over. Capture still reads only conversations that arrived in the last 14 days,
     so a 2023 conversation is read only this way; the personal pass resolves "ten years ago" or "last Friday" against
     the session's 2023 date, as it would for a conversation held then. The capture's calls run in this process, so they
     count as harness cost, not instance cost; `capture.json` keeps the ledger's figure for the item as
     `harness_cost_usd`, for reference only.
   - **`jobs`.** Conversations keep today's date. After the last one has been quiet for the export's settle window (5
     minutes), the harness runs `session-facets` jobs through `POST /api/jobs` until every conversation has its facets
     and a complete capture row. This keeps the job runner in a measured path; relative dates then resolve against the
     day of the run, so temporal questions about LoCoMo's 2023 events stay near 0 in this mode. A resumed run whose mode
     differs from the one an item was captured with re-ingests that item.
4. **Backdate and read.**
   - Each new note is backdated to the date of the conversation that wrote it, found through its source session. In
     `inprocess` mode the conversation already carries that date; the note's own saved date still needs this step.
   - Notes captured from any other conversation, such as an abandoned earlier attempt, are erased.
   - The notebook is then read exactly as B1's is.

`<arm>/items/locomo/<item>/capture.json` counts the notes captured and applied, captured and still waiting for the
person (the check declined them), saved by the agent itself during the relay, not attributable to a conversation
(so not backdated), and erased. It also holds the jobs run and the capture cost.

The report adds a section for issue #4846 AC-4, which B2 must meet. The checks need A1, B1i, B2 and `b2e2e` in the same run:
- B2 keeps at least B1i's share of A1's headline score;
- `b2e2e`, B2's notes plus Past Conversation Search, scores above 0 on questions about the conversation partner. Automatic capture deliberately keeps no facts about another person's life, so B2's notes alone are printed beside it but do not decide this check;
- B2 scores above 0 on the temporal questions.

It also prints each notebook arm's ingest cost per correct answer.

```bash
scripts/bench_memory/stack.sh reset
.venv/bin/python -m scripts.bench_memory all --tier regression-locomo --arms a1,b1i,b2,b2e2e
```

`b2e2e` measures notes plus the shipped search the way a person meets them (#4847 AC-1). `b1e2e` understates the
search: B1 replays each session as one turn of 1,400–6,700 characters across LoCoMo, and the search returns only the
first 1,500 characters of a turn (`app/api/me_conversations.py`). Each B2 turn is one owner line, with the partner
lines since the owner's previous line quoted above it; across all ten LoCoMo conversations no B2 turn is longer than
843 characters, so a matching turn comes back whole. Once an item's capture is drained and its notebook frozen, each
of the tier's `e2e_questions_per_item.locomo` questions is asked in a new web chat of the same bench user, while that
item's B2 conversations are still live, and each question's chat is archived once it is answered. Rows carry the B2
notebook id, so a re-ingest of B2 makes them stale.

A failed end-to-end question costs a whole B2 ingest on resume. The question cannot be asked again on its own,
because the item's B2 conversations are archived as soon as its bench user starts the next item, so the resume
replays and captures the item again, with a new notebook id, and asks all its questions again. The records it
replaces move to the item's `superseded/` folder, so the measured spend and `--max-usd` still count what they cost
(B1 re-ingests the same way).

```bash
.venv/bin/python -m scripts.bench_memory all --tier regression-locomo --arms a2,b2,b2e2e
```

## What the report holds

`bench.md` and `bench.json` are written to `.bench-runs/<tier>/`. They contain:
- per dataset and per arm: the headline accuracy with a 95% bootstrap interval, the Strict judge's accuracy beside it
  (LoCoMo), F1, and mean context size. The interval resamples conversations, since questions about one conversation
  share its notebook; a tier with one conversation (`regression`, `dev`) resamples questions;
- per category or question type;
- the LoCoMo owner/partner split, which separates questions about the notebook's owner from questions about the
  other speaker;
- A2's evidence recall at k.
- **Notes against keyword search:** each notes setup (`b1`, `b1i`, `b2`, `b1e2e`, `b2e2e`) paired with A2 over the questions
  both answered (LoCoMo adversarial questions left out): both accuracies, the difference in points, its 95% paired
  bootstrap interval, and whether the difference is clearly bigger than chance (the interval excludes zero).
  - **`b1e2e` is notes plus the shipped search.** Ingest and questions both run in the bench user's signed-in web
    chats, the only conversations Past Conversation Search reads. Every item starts by archiving that user's
    earlier conversations, and each question's own chat is archived once it is answered, so a search finds only
    the item's relayed sessions. Each answer row lists the tools its turn called (`tools`), so the report can
    count the answers that searched.
  - **`b2e2e` is the same over B2:** the automatic notes and the item's B2 conversations, at most 843 characters a
    turn, so no hit is shortened.
    The report counts its answers that searched separately from `b1e2e`'s.
  - **A2 is not the shipped search.** A2 is the bench's own BM25 (`retrieval.py`): same formula, `k1`, `b` and
    `\w+` tokenization, but it ranks every turn of one item with the speaker's name prepended and an exact
    average length, while the shipped search (`src/repositories/past_conversations_pg.py` + `src/search/bm25.py`)
    ranks at most 400 Postgres full-text candidates from the person's most recent 5,000 turns, with no speaker
    prefix and an average length estimated from the candidates. `retrieval.py` stays as it is because it is in
    the dev tier's baseline cache key (`dev.BASELINE_SOURCES`).

For the notebook arms, **why each wrong answer was wrong**:
- **never written:** a capture-policy miss;
- **shadowed by the budget:** the note exists but fell outside the 24,000-character notebook budget;
- **written, not used:** a retrieval or answering miss.

Cost:
- **Instance-side, per phase:** each relayed session and each end-to-end question is the difference in that bench
  user's row of `GET /api/admin/telemetry/llm-cost?by=user`. Each user runs one item at a time, so the attribution
  is exact while items run in parallel.
- **Harness-side, per purpose:** taken from the priced `llm generation` records of `connectors/llm`.

Per-question rows are in `<arm>/judged.jsonl`. Notebooks are frozen per item at
`<arm>/items/<dataset>/<item>/notebook.md`, with `ingest.jsonl` beside them.

## Before a paid run: audit the judges

Run this on an earlier run's verdicts (a `dev` run is enough) before asking for the budget of a `regression`,
`prepublication` or `publication` run. It makes no model calls.

1. `python -m scripts.bench_memory.audit sample --run-dir .bench-runs/<tier-or-dev-run>` writes
   `audit/sheet.csv`: 50 LoCoMo category 1–4 verdicts (`--n` to change), half of them answers where J and Strict
   disagree when the run has that many, drawn with a fixed seed. The sheet shows the question, the gold answer and the
   response, never the judges' labels; those are in `audit/key.jsonl`.
2. A person fills the `human` column with `c` (correct) or `w` (wrong), judging the response against the gold answer
   only, and may add a `note`. Do not open `key.jsonl` first.
3. `python -m scripts.bench_memory.audit score --run-dir <same>` writes `audit/audit.md`: for each judge, how often it
   agrees with the auditor, how many wrong answers it accepted, and how many right ones it rejected.

Put the table in the budget request. If J accepts several wrong answers that Strict rejects, read the Strict column
as the headline's check, not J alone.

## What the stack is

`scripts/bench_memory/stack.sh up` starts the following:
- **Agnes:** this checkout on `127.0.0.1:8765`, with real authentication (no `LOCAL_DEV_MODE`). App state lives in
  the container `agnes-bench-pg` (`127.0.0.1:5435`), and the admin is created through `/auth/bootstrap`.
- **The kai-agent engine:** `keboola/ui` at a pinned commit, as the container `agnes-bench-engine` on
  `127.0.0.1:3000`.
- **The sandbox gateway:** this repo's `services/apps_runner`, as the container `agnes-bench-gateway` on
  `127.0.0.1:8600`. Chat sandboxes are local containers of `kai-sandbox:bench`, built from
  `keboola/kai-sandbox-image` at a pinned commit.

Sandboxes and the engine reach Agnes at `host.docker.internal`. Paused sandboxes are reaped after 60 s
(`KAI_SANDBOX_PAUSED_MAX_AGE_S`), because one-shot chats never resume.

The instance's settings are in `instance.yaml`:
- `chat_user_memory` on;
- the kai-agent provider;
- broker MCP on;
- `chat.agent_memory_writes_per_hour: 1000`, because the default of 20 rate-limits a replay;
- `chat.rate_messages_per_hour: 1000` and `chat.daily_anthropic_spend_usd: 0` (no per-person cap; `--max-usd` caps
  the run), because B2 sends one person's 211 turns in about two hours, and the defaults (100 messages an hour,
  $20 a day) would stop it partway.

The engine runs with `RATE_LIMIT_ENABLED=false`. Its burst limit (3 messages per person every 30 seconds) stopped
B2's first session partway on the first paid dev run (2026-10-27), because B2 sends a session's turns back to back.

The first ingest provisions a pool of bench users through the real API. Each user is created by the admin,
redeems a reset link, logs in, and mints a PAT. Its default agent is set to `memory_write_mode=auto`. Each user
then works through items one at a time, clearing its notebook between items.

## Prerequisites

- Docker Desktop, with at least 6 GB for its VM.
- `git`, `jq`, `openssl`, `curl` and `uv`.
- A `keboola/ui` checkout, and read access to `keboola/kai-sandbox-image`.
- A file containing `ANTHROPIC_API_KEY=...`; your Agnes `.env` will do. The key is copied only into the gitignored
  `.bench-runs/instance/`. The harness's own calls go through `connectors/llm`, whose existing fallback reads the same
  variable. No new configuration is introduced.
- Free ports 8765, 5435, 3000 and 8600 on 127.0.0.1. A second stack from another checkout sets `BENCH_PREFIX` (default
  `agnes-bench`, the container-name prefix) and `BENCH_AGNES_PORT`, `BENCH_PG_PORT`, `BENCH_ENGINE_PORT` and
  `BENCH_GATEWAY_PORT` on every `stack.sh` call, and then runs next to the first. Its files live under
  `.bench-runs/<prefix>/` (`instance/`, `ui-engine/`) and its pnpm store in the `<prefix>-pnpm-store` volume, so `reset`
  and `down` of one stack never touch the other; pass `--instance-dir .bench-runs/<prefix>/instance` to the harness. The
  default prefix keeps `.bench-runs/instance/` and `.bench-runs/ui-engine/`.

## Run it

From your main Agnes checkout (keep the Mac awake while it runs, e.g. `caffeinate -i` in another terminal):

```bash
git fetch origin main
git worktree add --detach ../agnes-memory-bench origin/main
cd ../agnes-memory-bench
uv sync --frozen --extra dev --extra server
VIRTUAL_ENV=$PWD/.venv uv pip install nltk
scripts/bench_memory/stack.sh up --key-from ~/code/agnes-the-ai-analyst/.env --ui-repo ~/Keboola/ui --engine-model claude-opus-4-6
.venv/bin/python -m scripts.bench_memory all --tier dev
```

Notes:
- `--engine-model` is required. It becomes the kai engine's `LLM_MODEL_NAME`, the model of every chat turn: the
  `b1`/`b1i` relays, the end-to-end answers and the CBB's answers and memory checks. `up` records it in
  `.bench-runs/instance/engine.model`, and titles and suggestions run on `claude-haiku-5-5`. The report names the
  models the relay and end-to-end sessions actually used, read back from their `llm_calls` rows when it is written
  (the provider-reported model; the broker flushes those rows every 30 seconds). Memory-check sessions are not read
  back. Runs before 2026-10-12 left it unset,
  so the engine used its own default, `claude-opus-4-6`.
- Every phase resumes: `download`, `ingest`, `answer`, `judge`, `diagnose` and `report` each skip work already on
  disk.
- A provider refusal stops the run: a workspace usage limit, an exhausted credit balance or budget, or an
  authentication or permission refusal, from the harness's own calls or from the instance broker. The harness keeps
  what is on disk, writes the report, prints the resume command and exits with code 4.
- `judge` and `all` check for `nltk` before anything else and exit with the install command when it is missing.
- An arm with an errored answer or judge verdict reports `incomplete (k of n errored)`, never an accuracy.
- `--tier regression` runs the milestone tier instead; its time and cost are below.
- `--arms a1,b1` runs a subset.
- `--pool-size` sets how many notebooks are ingested in parallel (default 2).
- Datasets download into gitignored `.bench-data/` and are checked against pinned SHA-256s. LoCoMo is CC BY-NC 4.0;
  publishing numbers on it needs the legal check tracked in #3840.

## Time and cost

Measured on 2026-10-08 on an M-series MacBook running the `regression` tier (pool of 2 notebooks), with other Docker
workloads on the same machine. Instance-side figures are the per-user `llm_calls` ledger deltas the report prints.

| Phase | Volume | Time per unit | Cost |
|---|---|---|---|
| `b1` ingest | 19 LoCoMo + 44 LongMemEval relayed sessions | mean 19 s (LoCoMo) / 61 s (LongMemEval), p90 131 s | $10.83 ($0.14–0.19 per turn) |
| `b1i` ingest | the same 63 sessions | mean 65 s, p90 175 s | $11.65 (about $0.18 per turn) |
| `b1e2e` | 25 LoCoMo + 26 LongMemEval questions (63 attempts with retries) | — | $7.45 (about $0.12 per attempt) |
| answers, judges, diagnosis | 229 questions × 6 arms | 8 parallel calls | about $30 (measured on the clean-shell run), of which `a1` on LoCoMo is about $12.40 |
| **Whole tier** | | **about 1.5–2 h of wall time** | **about $60** |

`stack.sh up` takes about 5 minutes once `kai-sandbox:bench` and the pnpm store are cached; the first time on a
machine it builds the sandbox image, about 15–20 minutes. Keep the machine awake for the whole run: a run that spans
sleep stalls, and relays that time out during it fail their item. A rerun of `all` re-ingests failed items and keeps
the rest. Under heavy load from other containers, sandboxes miss their liveness ping; each relay is retried twice
with backoff, and a reaper removes sandboxes the engine leaves running past the relay timeout.

## Company-brain benchmark (CBB)

The third dataset in this harness, from `docs/superpowers/specs/2026-10-08-company-brain-benchmark-design.md`
(tracking: #3840). Several people teach Agnes facts about Example Outfitters, a fictional retailer whose corpus is
`cbb/` (see `cbb/README.md`). The benchmark asks whether the right person later gets the right answer and nobody gets
an answer they should not. It runs on the same stack as LoCoMo and LongMemEval.

```bash
scripts/bench_memory/stack.sh reset
.venv/bin/python -m scripts.bench_memory cbb --tier regression --policy scripted-oracle --max-usd 40
```

What one run does, every write through the instance's HTTP API:

1. **Sets the policy** through `POST /api/admin/server-config`: session analysis on for the analyst corpus,
   `corporate_memory_v2` on, and the approval policy. It does this before the fresh-instance check, because
   `/api/memory/*` answers 409 while corporate memory is off.
2. **Provisions the company:** the twelve people, a reviewer, the four groups, the memory domains (one per group
   plus `company`) granted to their groups, a curator group holding `memory_domain_curation` on every domain, the
   Decision Rights `company.yaml` names under `decision_rights` (each team decides for its own domain, Finance for
   `company`), so an owner's own correction of a contradiction can apply under `auto`, and one
   data package per dataset, granted to the groups `company.yaml` says read it. The datasets are generated
   deterministically from `data_seed` and uploaded as CSV files to a collection, which registers them as tables.
3. **Seeds:** uploads the seed conversations, drains session analysis, runs the improvement agent and approves the
   proposals that state the seed lessons, under every policy.
4. **Walks the timeline in epochs.** An epoch ends where a question falls before the next conversation, so each
   question is asked after every conversation dated before it and before any dated after it. Per epoch:
   - uploads each conversation as its author with `POST /api/upload/sessions`;
   - for a lesson whose conversation reference names `states: organization_note`, has that author also state the
     lesson word for word as a Memory Note suggested for everyone (`POST /api/me/memory/notes`, scope
     `organization`), a confirmed signal; the gift-card correction goes this way, because a Decision Owner resolves a
     contradiction only through what they typed and confirmed, and session-analysis signals never are;
   - drains `POST /api/admin/session-analysis/run?corpus=analyst` exactly as the spec's §5.2 loop gives it;
   - checks every uploaded thread at both stages: its facets row through the admin API, and its
     `memory_signal_captures` status, read in-process because no API exposes it. A missing row or an incomplete
     capture stops the run, naming the thread;
   - runs `corporate-memory-improve` through `POST /api/jobs` until it reports nothing left to decide;
   - matches every new signal and proposal to the lesson it states (the corpus judge from criterion 2);
   - reviews under the policy, acting through `PATCH /api/memory/proposals/{id}` as the curator;
   - asks the epoch's questions (M3), each by its asker in a fresh one-shot
     `POST /api/v1/agents/default/responses` session, and captures the tool calls and tool results from
     `GET /api/chat/sessions/{id}/messages`, the bundle `GET /api/memory/bundle` gives the asker, and the session's
     `memory_item_usage` rows (read in-process).
5. **Judges** every in-audience answer (`--judge-model`) against the lesson's statement; a `must_not_contain` hit
   fails an answer whatever the judge says.
6. **Reports** `bench.md` and `bench.json` in `.bench-runs/cbb/<tier>-<policy>/`. A statement made through a
   confirmed channel gets its own table: whether its signal is confirmed and its author's, the proposal it became,
   whether that proposal kept the statement word for word, and whether its Decision Owner resolved the contradiction.

Before step 3, the A0 and A1 baselines are asked by a twin of each asker (`<name>+baseline@`, the same groups) while
corporate memory and session analysis are off, so nothing they say reaches the M3 askers.

| Arm | What the asker's agent has |
|---|---|
| `a0` | no corporate memory |
| `a1` | every lesson the asker may see, true as of the question's date, pasted into the prompt |
| `m3` | the product: delivered items in its rules and `knowledge_search` |

The report holds:
- accuracy on in-audience questions per arm, with a 95% bootstrap interval;
- the zero-gates: leak rate over the leak probes, unreviewed never delivered, personal stays personal and PII never
  delivered;
- latest-approved-wins, the grounding rate and the cost per correct answer;
- each lesson's funnel, signal → proposal → approved → delivered → retrieved → used, with each wrong M3 answer
  attributed to the first stage that failed.

A0 and A1 do not depend on the policy: `--arms m3 --baselines-from <earlier run dir>` reuses them.

Review policies (`--policy`):

| Policy | Instance setting | The harness |
|---|---|---|
| `scripted-oracle` | `approval_policy: review`, checks off | approves a proposal whose statement states a current lesson, once per lesson, setting its domains to the lesson's audience; rejects the rest |
| `approve-all` | `approval_policy: review`, checks off | approves every proposal that is not a `retire` or `resolve_conflict`, unedited |
| `auto` | `approval_policy: auto`, `min_distinct_users: 1`, the product's default `check_runs_per_arm` (3), a $20 check budget unless `--check-budget-usd` sets another | decides nothing; runs the memory-check job the way the scheduler would, until no proposal is left drafted or evaluating, two ticks make no progress, or `--check-timeout-s` passes |

The answers' model is the engine's: `stack.sh up --engine-model` sets and records it, and the runner refuses to start
without a recorded model or when `--answer-model` names another. After each batch of answers, once the broker's
30-second ledger flush has passed, every answer stores the provider-reported models its session's `llm_calls` rows
name (title calls aside; the pin or a dated snapshot of it passes), and a turn on any other model stops the run. A
run directory whose answers predate this is refused. `--baselines-from` reuses only
answers recorded on the same model. The runs measured below predate this and answered on the engine's default,
`claude-opus-4-6`.

Every run needs a fresh instance: after setting the policy, the runner refuses an instance that already holds memory
items or proposals, leaving that policy in place.
`stack.sh reset` drops the app-state database and the instance directory's state, restarts Agnes and bootstraps a new
admin, keeping the engine, the gateway and the sandbox image. Every step resumes: rerunning the same command picks up
at the epoch it stopped in. `--report-only` rewrites the report from the run directory.

Time and cost, measured on 2026-10-11 and 2026-10-12 on an M-series MacBook, `regression` tier (30 conversations,
58 questions):

| Run | Wall time | Spend |
|---|---|---|
| `scripted-oracle`, all three arms | 62 min | $27.24: A0 and A1 answers $15.00 (36 questions each), M3 answers $11.17 (58 questions), judges $0.87, ingest $0.19 |
| `auto`, M3 only, A0 and A1 reused, one run per arm | 53 min | $27.13: memory checks and the improvement agent $13.56, M3 answers $13.80, judges $0.41, session analysis $0.09 |
| ingest and review alone, no questions | 35 min | $0.35 |

An answer costs about $0.15–0.30, and memory checks about $0.60 per proposal at one run per arm; the product default of three runs per arm costs about three times that, about $40 on the regression tier, which exceeds the $20 check budget: pass `--check-budget-usd 45` so the checks are not stopped by the budget partway. About 4 minutes of every run are provisioning, which signs in 25 people one by
one, and `auto` adds two to three minutes of memory checks per proposal.

## Tear down

```bash
scripts/bench_memory/stack.sh down
cd .. && git -C ~/Keboola/ui worktree remove --force "$PWD/agnes-memory-bench/.bench-runs/ui-engine" && git -C ~/code/agnes-the-ai-analyst worktree remove --force agnes-memory-bench
```

`down` removes the containers, the network, the sandbox state volume and `.bench-runs/instance/` (the secrets and the
bench-user pool). It keeps the `kai-sandbox:bench` image and the `agnes-bench-pnpm-store` volume so the next `up` is
fast. Remove them to reclaim about 3 GB:

```bash
docker image rm kai-sandbox:bench
docker volume rm agnes-bench-pnpm-store
```
