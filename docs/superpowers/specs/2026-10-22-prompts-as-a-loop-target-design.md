# Agent instructions as a target of the improvement loop

**Date:** 2026-10-22 · **Status:** approved design, rulings settled (§13) · **Refs:** TEAG-293, #4330 ·
**Builds on:** [corporate memory rebuild](2026-10-01-corporate-memory-rebuild-design.md) §11 (phase 3),
[Session Analysis v2](2026-10-14-session-analysis-v2-taxonomy-design.md) §3.5–3.6 (Topic Findings, skill
proposals), SA2-14 (skill checks on a shadow agent; plan on branch `feat/sa2-14-skill-apply`),
[agent profiles](2026-07-21-agent-profiles-and-agent-api-design.md) ·
**Privacy posture:** #4063

## 0. Summary

The improvement loop changes two things today:

- **Corporate memory,** what is true. Memory proposals come from taught or corrected conversations.
- **Skills,** how to do one kind of task. Skill proposals come from low-success Topic Findings whose
  failures are procedural (SA2-13, SA2-14).

This spec adds a third target: **an agent's own instructions**, meaning how one agent conducts itself across
every task. An **Instruction Proposal** (`target_kind='prompt'`) is drafted only when the evidence shows the
agent's behaviour is the problem, and it is the last resort: memory first, then skills, then instructions.
That order matches the Company Brain Map ("prompt change last, because it can regress anything").

A proposal is:

- a small, bounded edit to one agent's instructions;
- checked on a shadow copy of that agent, with and without the edit, plus a regression set;
- reviewed by the agent's owner, and also by an admin when the agent is shared;
- applied as a new revision that can be rolled back.

It never carries one person's data or preferences to the other people who use the agent.

No code ships with this spec. §12 lists the build slices.

## 1. Where an agent's instructions come from today

`app/chat/agent_profile.py::build_profile` resolves an agent's instructions at spawn from one of three
sources (`src/repositories/agent_prompt_bindings_pg.py`, `app/api/agent_instructions.py`):

| Source | Where it lives | History today |
|---|---|---|
| Inline | `agents.system_prompt` | None. An edit leaves an `agent.update` audit row with field names only (`app/api/agents_admin.py:1821`). |
| Instruction Artifact | an Artifact the agent follows at its latest version | Artifact versions |
| Git binding | a file in the Initial Workspace Template repository (`git_path`, `base_sha`) | git history |

Three other things shape a session and are **not** targets of this spec:

- **Platform rails** that `build_profile` adds, and the static `ChatProfile` registry. They are product code
  and change through PRs.
- **Standing Instructions,** one person's lasting preference for one agent. Each person's are private to
  them, and only the agent's owner may share one of their own with everyone who uses the agent (GLOSSARY).
  A preference the loop sees in one person's conversations belongs there, never in the agent's
  instructions (§7).
- **The agent's memory notebook** (`agent_memories`), owner-governed through `memory_write_mode`.

The workspace prompt (`instance_templates` key `claude_md`, `/api/admin/prompts/workspace`) shapes every
default-agent session on the instance. It is an organisation-wide instruction. It is out of v1 (§13, default
D1) and comes in a later slice under admin-only review.

## 2. What counts as evidence

A finding can point at four causes, and the loop routes each one to its own owner:

| Cause | Example | Goes to |
|---|---|---|
| What is true is missing or wrong | "the agent doesn't know Q3 closes on 15 Oct" | memory proposal |
| How to do one kind of task | "for regional revenue it skips the currency conversion step" | skill proposal (SA2-13) |
| How the agent behaves, across tasks | "this agent answers before asking which period the person means, in every Topic" | **Instruction Proposal** |
| Data, tools, platform | a missing table, a failing tool | the existing data-request and issue routes |

### 2.1 Per-agent findings

Topic Findings (SA2-12, #5157, in review) are evaluated per Topic, over everyone's conversations. Facets
already carry `agent_id` (migration `0320_session_facets_user_agent`), so the findings job gains an **agent
scope**. It evaluates each named agent with enough traffic over the same window:

| kind | condition (defaults are `instance.yaml` keys under `session_analysis.findings.agent`) |
|---|---|
| agent low success | the agent's success rate is ≥ 15 pp below the instance's on the same Topics, n ≥ 20, ≥ 3 distinct people, behavioural failures (`misunderstanding`, `incomplete_response`, `quality_issue`) ≥ 60% |

It is stored in `session_topic_findings` with an `agent_id` column and the agent instead of a Topic node. It
keeps the same status lifecycle and the same "a finding changes nothing by itself" rule.

The three failure types are coarse for this purpose. `misunderstanding` means answering a different
question, which covers "answered before asking which period" only loosely. So precision comes from §2.2
and the drafter's behaviour decision, not from the failure types alone.

**A behavioural-correction signal does not exist yet.**
- The knowledge signals are closed to `user_taught`, `user_corrected`, `source_gap`, `knowledge_missing`
  and `user_stated_self` (`src/session_analysis/signals.py`).
- `user_corrected` covers only corrections about the organisation or its data.
- The signals prompt says outright that preferences about how the assistant writes or formats are not
  knowledge signals.
- A second finding kind, "agent repeated correction" (people correcting how the agent behaves, from ≥ 3
  distinct people at ≥ 2× the instance's rate), therefore needs a new signal kind. That means a
  `SIGNALS_PROMPT_VERSION` bump.
- Prompt versions are sequenced by the memory track (Session Analysis v2, D8), so this is slice P2b. It is
  not part of P2.

### 2.2 Qualifying for an Instruction Proposal

The instruction drafter runs on an agent finding only when all of these hold. Each one is checked by rule
before any LLM call:

1. **Across tasks, not within one.** The failures span ≥ 2 Conversation Topics on that agent. A failure
   confined to one Topic is a skill question and goes to SA2-13's drafter.
2. **Not already explained.** No open memory proposal or skill proposal answers the same evidence. When
   one exists, the agent finding waits for its outcome and re-evaluates after the next window.
3. **Many people, not one.** At least 3 distinct people. No one person contributes more than a third of
   the evidence conversations. This is the boundary between an instruction and a Standing Instruction (§7).
4. **The agent has instructions the loop can edit.** Its source is inline or an Instruction Artifact, and
   it is not a Personal agent's built-in rules. A git-bound agent qualifies, but its apply is a hand-off
   (§6).

The drafter then decides, like SA2-13's procedural decision, whether the cause is behaviour. It records the
decision and its reason on the finding, and drafts only when the answer is behaviour.

## 3. The proposal

An `improvement_proposals` row with `target_kind='prompt'` and `target_id='agent:<agent_id>'`.

- **The edit is bounded.** It holds one change: add, replace or remove **one section** of at most 1,500
  characters, as `{operation, anchor, before, after}`. It is never a full rewrite. A reviewer reads a diff
  of a few lines, not two versions of a long prompt.
- **It is pinned to a base.** It carries the revision it was drafted against: an inline revision id
  (§6), an artifact version, or a git sha. If the instructions changed since, apply answers
  `409 instructions_changed` and the proposal is re-drafted on the next run, never merged blind.
- **It changes text only.** It never changes scope, tools, model, budget, `memory_write_mode`, sharing or
  credentials. The schema has no field for them.
- **It states behaviour, never facts.** "Ask which period before computing a period total" qualifies.
  "Q3 closes on 15 Oct" does not; that is memory, which has domain scoping and an audience. The drafter is
  told so, and §7's validator enforces it.

## 4. Who reviews

| Agent | Decides |
|---|---|
| Private (owner only) | the owner |
| Shared with one or more groups | the owner **and** an admin, two different people (ruling R1) |
| Personal agent | the owner. It is never shared, and only its non-built-in instructions qualify. |
| Workspace prompt (later slice) | an admin |

- **Where.**
  - The owner sees the agent's open proposals in a **Suggested changes** section of the `/agents`
    builder. It renders only for the owner, like the other owner sections.
  - An admin sees prompt proposals on the Improvement page beside memory and skill proposals.
  - A shared agent's proposal shows each approval separately. It applies when the second approval lands.
  - Either party's reject closes it.
  - **Where approvals are stored.** `improvement_proposals` has a single `decided_by`, so the first approval
    lands in the payload as `approvals: [{role, user_id, at}]`, written under the proposal's row lock. The
    second approval sets `decided_by` and applies. A second approval by the user who gave the first is
    refused (`409 second_approver_required`).
- **What the owner may see.** Only aggregates: counts, Topic names, failure types, the drafted edit and
  the check results. Never other people's conversation summaries. An Agent Conversation is private to its
  person and "the agent's owner cannot read it" (GLOSSARY), and the review screen must not become a way
  around that.
  - Topic names are written by an LLM from conversation content. Near the evidence floor they are the one
    free-text channel to a non-admin owner, so each passes the §7 validator before an owner sees it. A
    name that fails shows as "a Topic".
  - An admin sees what the Improvement page shows admins today.
- **Never applied automatically.** `src/corporate_memory/policy.py` already sends every non-memory
  `target_kind` to review, so `auto_apply_if_allowed` never applies one. A prompt proposal keeps that, and
  the approve path refuses an approval that did not come from the review route.

## 5. The shadow check

The SA2-14 machinery is reused, with the shadow widened from the default agent to a named one.

- **Shadow copy of the agent.**
  - A check session for a prompt proposal spawns as the check-runner user. A new
    `render_check_session_instructions(session)` hook, beside SA2-14's skills hook and at the same three
    spawn seams, gives that session the target agent's resolved instructions:
    - the candidate arm with the edit applied to the base revision;
    - the baseline arm with the base revision unchanged.
  - It pins the agent's model. It keeps the runner's own data grants: the check never runs with the
    owner's authority. That is the #4063 posture for any run on text the owner did not write.
  - `overlay_fingerprint` is the hash of the instruction text the session received, and an attempt
    without it is discarded, exactly as for memory and skills.
- **An Instruction Artifact the runner cannot read** is no obstacle. The text comes from the server-side
  resolution done for the proposal, not from the runner's own access. The results go only to reviewers,
  who can read it.
- **Checks.**
  - **Own checks:** two, drafted from the agent finding's evidence. They use SA2-14's rubric format and
    judge, and its filters (fenced data, contact redaction, copy filter, no names).
  - **Regression set,** larger than for skills because instructions touch every task:
    - the agent's own active checks from earlier applied proposals;
    - up to two checks per Topic of the agent's three busiest Topics, drafted once and kept as the
      agent's **standing set**;
    - the two memory checks nearest the edit.
  - A prompt proposal needs at least four regression checks to be checkable.
- **Verdict.** `score_evaluation`, unchanged. Its status alone does not decide approval: "no clear gain" is
  `unverified` with reason `no_lift`, just like every other unchecked outcome. The approve gate therefore
  reads the latest evaluation's reason:
  - status `verified`: approvable;
  - `unverified` with reason `no_lift`: approvable, because it gained less than the margin and lost no
    regression (a regression would have been reason `regression`);
  - reason `regression` (*Failed*): reject-only;
  - every other reason (*Couldn't check*: `no_checks`, `error`, `incomplete`, `budget_exhausted`, `stale`):
    reject-only too (default D3), because an unchecked instruction change is the change most likely to
    regress something nobody looked at.
- **Budget.** The same daily check budget. Claim order is memory, then skills, then prompts, so a prompt
  check spends only what the cheaper, safer targets left.

## 6. Versioning and rollback

**Inline instructions gain history.** A new PG-only table, `agent_instruction_revisions`, with one Alembic
revision:

- `id`, `agent_id`, `previous_revision_id`, `text`;
- `source`: `manual` \| `proposal` \| `rollback` \| `import`;
- `proposal_id`, `restored_from_id` (the revision a rollback copied), `created_by`, `created_at`.

- Every `agents_repo().create` or `update` that sets `system_prompt` writes a revision in the same
  transaction. That covers:
  - agent creation and `PUT /api/v1/agents/{id}` (`app/api/agents_admin.py`), which the CLI and the
    builder reach;
  - the entity builder (`app/api/entity_builder.py`);
  - Personal agent provisioning (`src/personal_agent/provisioning.py`);
  - template import;
  - an applied proposal.
  P1 starts with a sweep for every caller. `agents.system_prompt` stays the live copy, so `build_profile`
  is unchanged.
- `agents` is a frozen DuckDB↔Postgres pair. The revision write is Postgres-only. On a DuckDB-backed
  instance the repository writes no revision, and the history routes answer the typed `501
  requires_postgres_backend` (A3). The proposals switch already needs Postgres.
- The first revision per agent is backfilled from the current text (`source='import'`).
- **Rollback** writes a new revision copying an older one. Nothing is deleted. `POST
  /api/v1/agents/{id}/instruction-revisions/{revision_id}/restore` is owner-only, with the same two-key
  rule as §4 for a shared agent's rollback of a proposal-sourced revision.

**Instruction Artifact.**

The people who control an Instruction Artifact are its Editors, not necessarily the agent's owner. Binding
an artifact only needs the owner to read it (`src/voice/instructions.py`). One artifact can also be followed
by several agents (`agent_instruction_artifacts` is keyed by agent, and `artifact_id` is not unique).

- **Automated apply** happens only when both hold:
  - the artifact is followed by this agent alone, so R2 holds and no other agent changes;
  - the approving owner holds manage on it, so the version is authored by an Editor through
    `ArtifactsService`, the approved-author gate (rule 12).
- **Otherwise it is a hand-off,** as for git. Approval records the decision, and the artifact's Editors see
  the edit on the artifact as a proposed change. The loop never writes as a reader.
- Rollback restores an earlier version the same way, under the same two conditions.
- The agent follows the latest version, so nothing else changes.

**Git binding.** No automated write, the same as SA2-14's marketplace updates. Approval shows the edit
and the repository path. The repository's maintainers apply it, and the binding's divergence check picks
it up.

**What a rollback reaches.**
- The persona is rebuilt from the agent row at every spawn: a new session, a resume, and a sandbox renewal
  (`app/chat/manager.py::_resolve_native_persona` → `build_profile`).
- An apply or a rollback therefore reaches a conversation at its next spawn, including a long-lived Agent
  Conversation when its sandbox is renewed. A turn in progress never changes.
- `agent_config_hash` is computed from the effective prompt, so it changes from that spawn on.

**Watching after apply.**
- The proposal's checks become the agent's checks and re-run on the existing recheck cadence.
- When the agent's success rate on the finding's Topics drops by the finding's threshold over the next
  window, the owner (and an admin, for a shared agent) is told and offered a one-click rollback.
- Nothing reverts by itself (default D4).

## 7. Privacy

The rule from #4063: **an instruction change must never carry one person's data, or one person's
preference, to everyone who uses the agent.** An agent's instructions are read by every person who runs
it. Each of those people may see different data, and none of them can read the others' conversations.

1. **Evidence is aggregate and many-handed.** It holds facets only (labels, summaries, failure types,
   signal kinds), never transcripts. Two thresholds apply: at least 3 distinct people, and no person above
   a third of the evidence (§2.2). Personal drafts and private-session conversations are excluded, as for
   memory signals.
2. **One person's wish is a Standing Instruction, not a prompt change.** "This person always wants
   tables" is theirs to keep. The drafter is told to drop a behaviour supported by one person, and rule 3
   of §2.2 enforces it before any LLM call.
3. **The edit carries no data.**
   - `redact_contact_details` runs on the output.
   - The copy filter checks against the evidence text.
   - The drafter is told: no names of people, customers or companies, no identifiers, no figures.
   - A deterministic validator rejects an edit containing any number other than list numbering, any
     e-mail, URL or identifier-shaped token, and any capitalised multi-word name that appears in the
     evidence but not in the agent's current instructions.
   - A rejected draft finishes as *held* with the reason. It is never shown or retried with the evidence
     attached.
4. **Directive scan.** The existing `directive_findings` scan runs on the edit. Anything that tells the
   agent to ignore its rules, reach outside its scope, send data elsewhere or contact an address blocks
   the proposal before review.
5. **Reviewers see what they may already see.** The owner sees aggregates only (§4). The check runs as the
   runner, never as the owner (§5). Check answers shown to reviewers are the runner's answers, built from
   the runner's own grants.
6. **Untrusted text.** Every drafting and check prompt fences the evidence as data and keeps the rules in
   the `system` channel, as SA2-13 does.

## 8. How it fits agent profiles

- **"An agent can never exceed its owner"** is untouched. An Instruction Proposal changes text, and text
  cannot widen scope. The broker, `AgentPrincipal` and live scope recomputation enforce authority whatever
  the instructions say.
- **`agent_config_hash`** (§1 of the agent profiles design) is computed from the effective prompt. A
  revision applies from the next spawn (§6), and the hash changes with it, so an API caller sees that the
  agent changed.
- **The default agent** has an empty system prompt (agent profiles §1, "bit-for-bit today's chat
  behaviour"). The text its sessions follow is the workspace prompt, so default-agent behaviour findings
  wait for the workspace-prompt slice.
- **Instruction Artifact rules hold.** A person may use the agent only if they can read the Artifact, and
  an agent that can no longer read it refuses to work. Applying a proposal only adds a version.
- **Agent memory and Standing Instructions** stay outside the loop's write path, as §1 says.
- **Delegation** is unaffected. A delegate runs with its own instructions, and a finding is attributed to
  the agent whose session it was.

## 9. Surfaces

| Surface | Change |
|---|---|
| REST | `GET /api/v1/agents/{id}/instruction-proposals` (owner; admin for any), `PATCH …/{proposal_id}` approve/reject; `GET /api/v1/agents/{id}/instruction-revisions`, `POST …/{revision_id}/restore`. The admin list is `GET /api/memory/proposals?target_kind=prompt`, which needs `prompt` added to `TargetKind` in `app/api/memory_review.py`, and a `prompt` branch where `src/corporate_memory/review.py` raises `unsupported_target_kind` today. |
| Web | `/agents` builder: **Suggested changes** and **Instruction history** sections (owner only); Improvement page: prompt proposals with both approvals shown. |
| CLI | `agnes agent proposals list\|show\|approve\|reject`, `agnes agent revisions list\|show\|restore`. Not `agnes agent instructions`: that group is a person's own Standing Instructions (ruled 2026-10-25, P1). |
| MCP | None in v1: owner review is interactive. |
| Audit | `agent.instructions.revise` (revision id, source, proposal id, never the text), `memory.proposal_decide` with `target_kind=prompt`, `agent.instructions.restore`. |
| Docs | `docs/agents.md`, `docs/session-analysis.md`, `app/user_docs/` (owner guide), `GLOSSARY.md`: **Instruction Proposal** and **Instruction Revision**, with _Avoid_ "prompt proposal" and "system prompt change". |

## 10. Rollout

- **Switches.** Two rollout switches, both default off:
  - `agent_instruction_history` for revisions and rollback, which are useful on their own;
  - `agent_instruction_proposals` for agent findings, drafting, checks and review. It needs the
    history switch, `session_analysis_skill_apply` and `corporate_memory_v2`.
- **Database.** Postgres-only.
- **Order.** A dev instance first, with one shared and one private agent. Then the pilot instance's
  agents, with their owners told in advance.

## 11. Testing

Verified by running it. The new tests sit under the named exceptions:

- **Security:**
  - the §7 validator, with false-positive cases;
  - a single-person behaviour never reaches the drafter;
  - an owner's review payload carries no conversation summary;
  - auto-apply never applies a prompt proposal.
- **Non-obvious logic:** the §2.2 rules; the two-key approval state; rollback writing a new revision.
- **Migration:** the Alembic revision round-trips, including the backfill.
- **Basic coverage** of each new route.

## 12. Build slices

| # | Slice | Depends on |
|---|---|---|
| P1 | `agent_instruction_revisions`, the single write path, backfill, history and restore (REST, CLI, builder section) | none |
| P2 | Agent-scoped low-success findings (§2.1) and the qualifying rules (§2.2) | SA2-12 |
| P2b | Behavioural-correction signal kind and the "agent repeated correction" finding | P2, a `SIGNALS_PROMPT_VERSION` slot from the memory track |
| P3 | Instruction drafter, bounded edit, validator, directive scan | P2, SA2-13 |
| P4 | Named-agent shadow, the agent's standing check set, prompt checks | P3, SA2-14 |
| P5 | Owner and admin review, apply (inline and Instruction Artifact), git hand-off, post-apply watch | P1, P4 |
| P6 | Workspace prompt as a target, admin-only | P5 |

P1 carries one Alembic revision. It is reported to the brain coordinator before it is queued, because
brain migrations land one at a time.

## 13. Rulings

**Ruled on 2026-10-22** by the company-brain coordinator, as recommended:

| # | Ruling |
|---|---|
| R1 | A change to a shared agent's instructions needs both the owner and an admin, and one person cannot give both approvals. A private agent's owner decides alone. Owners see only counts, Topic names and check results. |
| R2 | A correction improves only the agent whose conversations produced the evidence. Nothing reaches other agents or the workspace prompt in v1. |

**Settled as conservative defaults:**

| # | Default |
|---|---|
| D1 | The workspace prompt is out of v1 (slice P6) |
| D2 | Git-bound instructions get a hand-off, not an automated PR (same as SA2-14) |
| D3 | A prompt proposal that could not be checked is reject-only |
| D4 | A drop after apply offers rollback; it never reverts by itself |
| D5 | Owners see aggregates only, never other people's conversation summaries |
| D6 | Prompt checks come last in the shared daily budget |

## 14. Out of scope

- Changes to platform rails or to the static chat profiles.
- Tuning model, tools or scope from findings.
- Cross-instance or fleet-wide instruction proposals.
- Channels with several agents (needs the channel design first).
