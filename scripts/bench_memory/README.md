# Memory benchmark spike — LoCoMo on a local Agnes

Throwaway spike for the design in
`docs/superpowers/specs/2026-10-08-memory-benchmarks-design.md` (PR #3829). It
runs one LoCoMo conversation (`conv-26`, 19 sessions, 152 questions in
categories 1–4) against four arms:

| Arm | What the answerer is given |
|---|---|
| A0 no memory | nothing |
| A1 full context | the whole conversation, every session dated |
| B1 Memory Notes, neutral relay | the `agnes_memory.md` a real turn receives, after each session was relayed to the default agent as one real one-shot turn |
| B1 Memory Notes, instructed relay | the same, but each relay ends "Keep anything worth remembering about me." — a diagnostic ceiling for the write path, never a headline |

Everything runs on the laptop. Nothing is published and no remote or shared
instance is used.

## What the stack is

`scripts/bench_memory/stack.sh up` starts:

- **Agnes:** this checkout, on `127.0.0.1:8765`, with real authentication (no
  `LOCAL_DEV_MODE`).
  - App state lives in a Postgres container, `agnes-bench-pg`, on
    `127.0.0.1:5435`.
  - The admin is created through `/auth/bootstrap`, and the harness gets a PAT.
- **The kai-agent engine:** `keboola/ui` at a pinned commit, run as a container
  (`agnes-bench-engine`) on `127.0.0.1:3000`.
- **The sandbox gateway:** this repo's `services/apps_runner`, run as a
  container (`agnes-bench-gateway`) on `127.0.0.1:8600`.
  - Chat sandboxes are local containers of `kai-sandbox:bench`, built from
    `keboola/kai-sandbox-image` at a pinned commit.
  - They run on the Docker network `agnes-bench-kaisbx`.

Sandboxes and the engine reach Agnes at `host.docker.internal`. There is no
tunnel and no hosted E2B.

The instance's settings are `scripts/bench_memory/instance.yaml`:
- `chat_user_memory` on;
- kai-agent provider;
- broker MCP on;
- `chat.agent_memory_writes_per_hour: 1000`, because the default 20 per hour
  would rate-limit a replay.

The bench user's default agent is set to `memory_write_mode=auto`.

## Prerequisites

- **Docker Desktop**, with at least 6 GB for its VM.
- **Command-line tools:** `git`, `jq`, `openssl`, `curl`, and `uv` (it
  provides Python 3.12).
- **Repository access:**
  - a local checkout of `keboola/ui`;
  - read access to `keboola/kai-sandbox-image`, which is cloned over HTTPS with
    your git credentials.
- **An Anthropic key:** a file containing `ANTHROPIC_API_KEY=...`. The Agnes
  `.env` of your main checkout is enough. The key is read from that file into
  the gitignored `.bench-runs/instance/` and nowhere else. The harness's own
  answerer and judge calls go through `connectors/llm`, whose existing fallback
  reads the same variable. No new configuration is introduced.
- **Free ports:** 8765, 5435, 3000 and 8600 on 127.0.0.1.

## Run it

From your main Agnes checkout:

```bash
git fetch origin claude/memory-bench-spike
git worktree add --detach ../agnes-memory-bench origin/claude/memory-bench-spike
cd ../agnes-memory-bench
uv venv .venv --python 3.12
VIRTUAL_ENV=$PWD/.venv uv pip install -e ".[dev,server]" nltk
scripts/bench_memory/stack.sh up --key-from ~/code/agnes-the-ai-analyst/.env --ui-repo ~/Keboola/ui
.venv/bin/python -m scripts.bench_memory all --reset-notebook
```

Adjust the two paths to your own checkouts. `nltk` supplies the Porter stemmer
that the official LoCoMo F1 uses.

The eval downloads `locomo10.json` into `.bench-data/` (gitignored). It checks
the file against a pinned SHA-256 and never commits it. LoCoMo is CC BY-NC
4.0.

## Time and cost

The table below records one clean-shell run (`env -i`, fresh worktree) on an
M-series MacBook, 2026-10-08.

| Step | Wall time | Cost |
|---|---|---|
| First `stack.sh up` on a machine without the images | ~15–20 min (sandbox image build, engine install) | — |
| `stack.sh up` with `kai-sandbox:bench` and the pnpm store cached | ~5–7 min | — |
| B1 neutral ingest, 19 relayed turns | ~6 min | ~$2.75 |
| B1 instructed ingest, 19 relayed turns | ~11 min | ~$3.40 |
| A1 answers, 152 × ~18k tokens | ~2 min | ~$12.40 |
| Other answers and the four judges | ~4 min | ~$5.60 |
| **Total eval (`all`)** | **~23 min** | **~$24** |

## Results

Results go to `.bench-runs/locomo-conv-26/`:

- `bench.md` and `bench.json` hold the summary: per arm, per category, and per
  question subject (the notebook owner vs the conversation partner), plus
  context size, ingest cost and harness cost.
- `<arm>/judged.jsonl` holds one row per question: question, gold answer,
  response, F1, the J judge's label and reasoning.
- `b1/` and `b1i/` also hold:
  - `ingest.jsonl`: per relayed session, its duration, notes before and after,
    and its cost read from the instance's `llm_calls` ledger;
  - `notebook.md`: the frozen notebook the answerer read.

Phases resume. Re-running `all` skips finished sessions and questions. Run a
single phase with `ingest`, `answer`, `judge` or `report`, and a single arm
with `--arm a0|a1|b1|b1i`.

## Tear down

```bash
scripts/bench_memory/stack.sh down
cd .. && git -C ~/Keboola/ui worktree remove --force "$PWD/agnes-memory-bench/.bench-runs/ui-engine" && git -C ~/code/agnes-the-ai-analyst worktree remove --force agnes-memory-bench
```

`down` removes the containers, the network, the sandbox state volume and
`.bench-runs/instance/`, which holds the secrets. It keeps the
`kai-sandbox:bench` image and the `agnes-bench-pnpm-store` volume so the next
`up` is fast. Remove those by hand to reclaim about 3 GB:

```bash
docker image rm kai-sandbox:bench
docker volume rm agnes-bench-pnpm-store
```
