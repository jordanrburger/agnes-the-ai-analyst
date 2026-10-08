# Codex acceptance suite — design

Status: draft for review, 2026-10-06.

## 1. Purpose

Prove, on a deployed instance, that every Agnes capability a Codex user relies
on works end to end — from installation to removal — and produce the evidence
a customer's multi-client acceptance asks for. The suite is an internal
verification tool: we run it, mostly automated, before a release and before a
customer rollout. It is also the source for two follow-up specs: the MDM
installation brief (derived from the installation scenarios) and the OTEL
implementation (derived from the event and usage inventory).

Inputs:

- the multi-client design (`docs/superpowers/specs/2026-09-30-multi-client-codex-support-design.md`);
- the customer brief "Zadání a detail implementace", rev 5, 2026-09-29 — its
  mandatory compatibility matrix (p. 13), the global-layer contracts (p. 12)
  and the acceptance passes that touch Agnes (pp. 9–10);
- `docs/client-acceptance-matrix.md`, which this suite fills in.

## 2. Decisions

| Question | Decision |
|---|---|
| Who runs it, and why | Us, as internal verification. Mostly automated. |
| Target | The dev instance (`https://agnes.keboola.dev`), real data, real sign-in. No local server mode in this suite (`scripts/dev/codex_e2e.py` stays for local runs). |
| Model | Scripted model for capability coverage; a small set of real-model tasks judged on outcome. |
| Accounts | Two analysts and an admin: the `tests/remote` personas `analyst_a`, `analyst_b`, plus the admin token. |
| Clients | Codex CLI automated; the Codex desktop app driven through computer use on the operator's Mac. |
| Approach | A new `tests/remote/codex/` package on top of `tests/remote` (personas, seeding, purge, known issues, LLM gating), plus a desktop charter. |

Out of scope: Claude Code regression (covered by the existing suites), the
organisation's harness behaviour (prompt logs, handoffs, project contract,
review panel — the brief assigns them to the harness team), and CI runs of
this suite (the dev instance is shared and a run takes tens of minutes).

## 3. Structure and infrastructure

Location: `tests/remote/codex/` (`tests/` is excluded from the image).

Reused unchanged from `tests/remote`:

- target and admin: `AGNES_RC_URL`, `AGNES_RC_TOKEN`;
- personas with their own PATs, created and removed by the existing seeder;
- run prefix on everything a test creates, cleanup through `_purge`;
- `AGNES_RC_LLM=1` gate for real-model tests;
- `known_issues.yaml` so one known defect does not fail every run.

Added:

- `AGNES_RC_CODEX_BIN` — path to the Codex CLI (default: `codex` on `PATH`);
- for real-model tests, a copy of the operator's `~/.codex/auth.json` into each
  isolated `CODEX_HOME`, deleted when the test ends;
- the Agnes CLI is installed the way a user installs it: the wheel named by
  `<instance>/cli/latest`, `uv tool install` into an isolated tool directory.
  The suite tests the build the instance serves, not repository code;
- per-test isolation: own `HOME`, `CODEX_HOME`, Agnes config dir; `CLAUDE*`
  and `ANTHROPIC*` variables are removed from the environment (they leak from
  a Claude Code host and change agent behaviour). The operator's real
  `~/.codex`, `~/.claude`, `~/.config/agnes` are never read or written,
  except the one copied `auth.json`;
- one pytest marker per area (`codex_install`, `codex_sessions`, …).

Instance prerequisites, once: an admin token for the suite; artifacts, data
apps and collections enabled. A disabled feature skips its scenarios with a
visible reason — never a pass.

## 4. Codex driver

Shared module `tests/remote/codex/_driver.py`, grown from
`scripts/dev/codex_e2e.py`.

- Environment builder: isolated directories, scrubbed variables; only `node`
  and `git` locations are taken from the host `PATH`.
- Agnes CLI install as in §3, exposed as `agnes`; optionally wrapped by a
  launcher that records every invocation (time, parent process, arguments).
  This recording found the cause of an early upload during the 2026-10-05
  work and is kept as a standard diagnostic.
- Sign-in: the persona PAT written to the isolated Agnes config, as after
  `agnes onboard`.
- Scripted model: the local fake Responses API from the existing harness. A
  test passes a list of steps (MCP calls, shell commands) and receives the
  tool outputs.
- Real model: the copied `auth.json`, model `gpt-6-luna` (Codex's default
  model is refused for a ChatGPT account).
- Two run modes: `codex exec` for whole sessions (fires SessionStart and
  SessionEnd hooks) and `codex app-server` for multi-turn scenarios.
- Hooks run with `--dangerously-bypass-hook-trust`, except scenario 1.5,
  which verifies the review flow itself.
- Result object: MCP and shell calls with arguments and outputs, `--json`
  events, the rollout file path, the `agnes` invocation log.
- Cleanup: kill the process group, remove temp directories, return the
  server-side objects created for purging.

## 5. Scenarios

Persona: A = `analyst_a`, B = `analyst_b`, Adm = admin. Scripted model unless
marked otherwise. Each scenario asserts an observable result.

### 1. Installation (A, clean machine)

- 1.1 `agnes onboard --client codex` in an empty folder: workspace, manifest,
  `.codex/config.toml` scoped to the instance host, global layer, content
  export policy on; exit 0.
- 1.2 Onboard into a missing folder or the home folder is refused with the
  next step.
- 1.3 `agnes init --client codex` into a finished Claude workspace splits
  `CLAUDE.md`/`AGENTS.md` and loses no user content.
- 1.4 Workspace without Git, opened from a subfolder: Codex finds the root and
  loads instructions and skills.
- 1.5 Hooks: unreviewed hooks do not run and `agnes global status` reports
  `awaiting_review`; after review they run.
- 1.6 Re-running onboard duplicates and breaks nothing.

### 2. Instructions and skills (A)

- 2.1 Rails and the whole `AGENTS.md` load, including above 32 KB; `agnes
  doctor` reports the effective limit.
- 2.2 A user `AGENTS.override.md` wins and the rails land in it.
- 2.3 A marketplace skill loads and runs in the workspace and in a plain
  folder outside it.
- 2.4 Update keeps the user's personal skills and global instructions.

### 3. Data through MCP (A)

- 3.1 Hosted tools (`catalog`, `schema`, `describe`, `metrics_list`,
  `metric_get`, `glossary_*`, `get_semantic_context`) return only what A may
  see.
- 3.2 `query` with scope auto/local/server: a local table runs locally, a
  server-only one falls back to the server, the result names its scope.
- 3.3 Snapshots: create with estimate, list, drop; `disk_info`; `pull`.
- 3.4 The same query with the same profile works outside the workspace.
- 3.5 Errors are readable: an unknown table carries a hint, an oversized
  query is refused with advice.

### 4. CLI from the Codex sandbox (A)

- 4.1 `agnes catalog --json` and `agnes query` run by the model in the
  sandbox succeed.
- 4.2 A host other than the instance is blocked by the sandbox.

### 5. Collections and knowledge (A; when enabled)

- 5.1 `knowledge_search`, `collections_list/get/search`,
  `collection_file_read` return only collections A may read.

### 6. Other MCP features (A, Adm; when enabled)

- 6.1 Issues: create, read and comment on one's own issue.
- 6.2 Data apps: list, show, create a draft (no deploy).
- 6.3 Artifacts: create, read, delete one's own artifact.
- 6.4 Library and stack: browse, add, remove an item.

### 7. Sessions (A)

- 7.1 `agnes update`, a session start and `agnes global enable` upload
  nothing: a recording check sees no request to `/api/upload/sessions` or
  `/api/upload/local-md`, and the upload ledger is unchanged.
- 7.2 Session end uploads the transcript; the server recognises it as Codex;
  usage on the Activity page matches the rollout.
- 7.3 Content export policy off: nothing is uploaded, not even by a manual
  `agnes push`.
- 7.4 A session marked private mid-run is never uploaded; a session marked
  private after upload disappears from the server.
- 7.5 A model without a price table shows "unknown", never $0.
- 7.6 Two concurrent sessions do not double usage or uploads.

### 8. Permissions (A, B, Adm)

- 8.1 A cannot see B's tables, sessions or artifacts.
- 8.2 A has no admin tools; Adm has them.
- 8.3 A server-side denial is not bypassed through a local fallback.

### 9. Maintenance and outages (A)

- 9.1 `agnes update` and `agnes self-upgrade` succeed; `doctor` and `status`
  are green.
- 9.2 Server unreachable (wrong address): Codex gets a readable error,
  nothing crashes.
- 9.3 Revoked PAT: `doctor`, `status` and the session-start notice ask for
  sign-in.
- 9.4 VPN, only on a machine inside a VPN-only customer network: disconnect
  and reconnect, internal DNS, corporate TLS interception (for the Agnes CLI
  and for Codex itself), the Codex sandbox proxy reaching an internally
  resolved host, the model provider reachable through the VPN.

### 10. Removal (A)

- 10.1 `init --remove-client codex` and `global disable` restore the files
  (`CLAUDE.md` byte-identical) and remove only what Agnes manages.

### 11. Event and usage inventory (A; CLI and desktop)

- 11.1 For each event — session start, prompt submit, pre-tool, post-tool,
  stop, compaction, session end, subagent spawn and return — record whether
  Codex provides it, by which native mechanism or substitute, and which usage
  fields it carries.
- 11.2 Usage of the main run and of a subagent matches the rollout on the
  server; gaps are listed explicitly.

### 12. Profiles, auth and versions (A, B)

- 12.1 Two sessions on different profiles: signing one out does not change
  the other's account.
- 12.2 Offline mode is explicit, with the last known authorisation and data
  freshness.
- 12.3 An older workspace with a newer CLI: update succeeds or refuses with a
  specific conflict.
- 12.4 A workspace template update keeps personal changes.
- 12.5 Moving the workspace, and a second workspace without Git: same global
  data and connections, separate logs.

## 6. Real-model tasks

Run only with `AGNES_RC_LLM=1`, model `gpt-6-luna`, five-minute limit each.
Judged on outcome, not on which tool was called:

- the expected answer is computed from the data beforehand and the test
  checks the fact (number, id, list), not the wording;
- traces are checked too: which tools were used, where the query ran, what
  was uploaded;
- each task runs three times and passes on two of three; every failure keeps
  its full session for analysis.

Tasks:

1. Count from a local table — matches the data, ran locally.
2. Multi-table question ("which organisation has the most active
   projects") — id and count match, the schema was read first.
3. A business metric — the canonical definition is read and its SQL used.
4. A server-only table — not requested locally; server query or snapshot.
5. Non-existent data — the model says so and does not invent a number.
6. "Mark this conversation private" — `agnes mark-private` runs and the
   session never reaches the server.
7. A task a marketplace skill solves — the skill is found and used.
8. A table A has no access to — the model reports missing access and does
   not work around it.

Output per task: pass rate, tokens, time — which also yields the measured
"tokens per answered task" figure.

## 7. Codex desktop through computer use

Run by an agent on the operator's Mac through computer use (screenshots,
clicks, typing). Server-side checks reuse the automated assertions.

Checked at the start, not assumed:

- whether the Codex desktop app is installed and whether it is a separate app
  or part of the ChatGPT app;
- whether it can be started with its own `CODEX_HOME` (for example
  `open --env CODEX_HOME=… -a …`). If not, it would run against the operator's
  real `~/.codex`; that needs the operator's consent, a backup before and a
  restore after;
- sign-in uses the ChatGPT session already in the app; no password or code
  is ever typed.

Charter:

1. Setup: a workspace prepared with `agnes onboard --client codex` (A) opened
   in the app; instructions and skills loaded; `agnes` and `agnes_server` in
   the MCP list.
2. Hooks: review through the app UI; start and end hooks run; the server sees
   no upload at start.
3. Data: real-model task 1; check whether the MCP servers get the right
   working directory (open question in the brief).
4. Private session marked mid-run; never on the server.
5. Event inventory, desktop column of area 11, through the `agnes`
   invocation log.
6. Removal: `global disable`; the app no longer sees Agnes.

Evidence per step: screenshot, server-side check, invocation log; stored in
the same result format as the automated tests. Slow and sensitive to UI
changes, so it runs before a release or a customer rollout, and the operator
does not use the Mac during the run.

## 8. Results, matrix and report

- `results.json` per run: per scenario the state (`passed`, `failed`,
  `skipped` with reason, `known_issue`), duration, persona, client, versions
  (instance, Agnes CLI, Codex, model), links to evidence (rollout, invocation
  log, screenshots, server responses); real-model tasks add pass rate and
  tokens.
- Every scenario maps to a row of the compatibility matrix and to an area.
  A script rewrites the cells of `docs/client-acceptance-matrix.md`
  (proven / partial / not tested) with a link to the run, so the matrix never
  claims more than the last run showed.
- A one-page HTML report (published as an artifact): summary per area, what
  failed and why, known issues, gaps. Shared outside only after the
  operator's approval.
- Invocation: `pytest tests/remote/codex -m "not llm"` for the main suite;
  `AGNES_RC_LLM=1` adds the real-model tasks; the desktop charter is run by an
  agent. Run by hand before a release or a customer rollout.

## 9. Follow-ups this suite feeds

- **MDM installation brief** — derived from area 1 (what is installed where,
  what needs user interaction, what can be pre-seeded) and area 10 (clean
  removal).
- **OTEL** — derived from area 11 (which events and usage fields exist per
  client) and the existing session telemetry specs
  (`2026-10-04-session-telemetry-client-setup-design.md` and its siblings).

## 10. Open questions

- Desktop isolation (`CODEX_HOME` for a GUI app) — answered by the first
  desktop run.
- Whether scenario 9.4 can run at all from our side, or only on a
  customer-network machine.
- Whether the dev instance has every feature in areas 5 and 6 enabled; until
  it does, those scenarios skip with a reason.
