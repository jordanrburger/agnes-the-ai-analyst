# Codex acceptance suite

Drives the real Codex CLI against a deployed Agnes instance and checks every
Agnes capability a Codex user relies on: installation, instructions and
skills, data and knowledge over both MCP servers, the CLI from the Codex
sandbox, sessions and the content-export policy, permissions, maintenance and
outages, removal, hook events, profiles, and a set of real-model tasks.

Design: [`docs/superpowers/specs/2026-10-06-codex-acceptance-suite-design.md`](../../../docs/superpowers/specs/2026-10-06-codex-acceptance-suite-design.md).

## What you need

- An instance URL and an **admin** personal access token for it. The suite
  seeds its own personas, groups, tables and packages (prefixed with the run
  id) and removes them afterwards.
- Codex CLI 0.159 or newer, on `PATH` as `codex` or named by
  `AGNES_RC_CODEX_BIN` (the file must be called `codex`; Agnes looks it up by
  that name).
- `uv` (installs the CLI wheel the instance itself serves, so the run tests
  what users get, not this checkout).
- For the real-model tasks only: a Codex `auth.json` from a ChatGPT sign-in.
  It is copied into each test's isolated `CODEX_HOME` and deleted afterwards.

Every test runs in its own `HOME`/`CODEX_HOME`/`AGNES_CONFIG_DIR`; your own
`~/.codex`, `~/.claude` and `~/.config/agnes` are never read or written.

## Run

Scripted runs (no model tokens, a local fake model drives Codex):

```bash
AGNES_RC_URL=https://<instance> AGNES_RC_TOKEN=<admin PAT> \
  pytest tests/remote/codex -m "remote and codex and not llm"
```

Real-model tasks (each runs three times, passes on two):

```bash
AGNES_RC_URL=https://<instance> AGNES_RC_TOKEN=<admin PAT> AGNES_RC_LLM=1 \
  AGNES_RC_CODEX_AUTH=$HOME/.codex/auth.json \
  pytest tests/remote/codex -m "remote and codex and llm"
```

Optional:

| Variable | Effect |
|---|---|
| `AGNES_RC_CODEX_BIN` | Codex binary to use |
| `AGNES_RC_CODEX_AUTH` | `auth.json` for the real-model tasks |
| `AGNES_RC_CODEX_RESULTS` | where `results.json` goes (default `tests/remote/codex/.results/`) |
| `AGNES_RC_VPN=1` | enables scenario 9.4 on a machine inside a VPN-only network |
| `AGNES_RC_KEEP_SEED=1` | keep the seeded data for inspection |

## Desktop app

The desktop scenarios are walked by hand (or by an agent with screen control)
following [`DESKTOP_CHARTER.md`](DESKTOP_CHARTER.md); each step records its
result with `python -m tests.remote.codex.record_manual …` into the same
results file.

## Results and the matrix

Every run writes `results.json` (one row per scenario: state, reason,
evidence). Turn it into an HTML report, and optionally rewrite the Codex
columns of [`docs/client-acceptance-matrix.md`](../../../docs/client-acceptance-matrix.md):

```bash
python scripts/dev/codex_acceptance_report.py
python scripts/dev/codex_acceptance_report.py --update-matrix
```

A skipped scenario is never counted as proven.

## A failing scenario

A failure that is a real product bug and not fixed in the same change gets an
entry in [`../known_issues.yaml`](../known_issues.yaml) (it then reports as a
known issue instead of failing the run) naming its open tracker in `issue` and,
in `match`, the failure it covers.
