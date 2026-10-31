# SA2-14 — Skill checks on a shadow agent, and apply

**Spec:** [`2026-10-14-session-analysis-v2-taxonomy-design.md`](../specs/2026-10-14-session-analysis-v2-taxonomy-design.md)
§3.6 and §9 (SA2-14) · **Builds on:** SA2-13 (#5177, skill proposals), SA2-12 (#5157, Topic Findings) ·
**Refs:** #4330, TEAG-293

**Status:** built on 2026-10-22. R1 and R2 were ruled as recommended on 2026-10-22. *As built* at the end
lists where the build differs from this plan.

## What SA2-13 leaves

- A skill proposal is an `improvement_proposals` row with `target_kind='skill'`. Its payload holds
  `skill` (name, description, body), `target` (`new`, or `update` of a marketplace or Store skill),
  `finding_id`, `node_id`, `topic_name`, `routing_reason` and `overlap_checked`.
- `CHECKED_TARGET_KINDS = {memory}` (`src/repositories/improvement_proposals_pg.py:43`), so a skill
  proposal is created `unverified` and never enters the check queue.
- Approving one answers `409 skill_apply_unavailable` (`src/corporate_memory/review.py::_reject_skill`);
  only an admin can see or decide it.
- Switch `session_analysis_skill_proposals` gates drafting.

## What the code offers (read 2026-10-22)

**Checks.** `check_runner.run_checks` claims proposals whose kind is in `CHECKED_TARGET_KINDS`. It drafts
checks, then runs each check on two arms (baseline, candidate) through `ChatTurnExecutor`. The executor runs
`run_one_shot(user_email=memory-check-runner, agent_id=None, memory_off=True)`. The candidate's change never
travels in the prompt:

- the attempt row records the arm and `proposal_ids`;
- at spawn, `render_check_session_rules` looks the attempt up by session id and renders the overlaid
  memory rules;
- it stamps `rules_fingerprint` and `overlay_fingerprint`;
- an attempt without the fingerprint is discarded (`_attempt_problem`).

Spawn calls it at three seams: `app/chat/session_context.py:446`, `app/chat/manager.py:4565` and
`app/api/kai.py:1455`. Every attempt is counted against one daily budget (`CheckBudget`,
`corporate_memory_v2.check_daily_budget_usd`, from the `llm_calls` ledger).

**Agent profiles cannot carry an inline skill.** Skills reach a session only as marketplace plugins or Store
installs (`resolve_user_marketplace`), and no request can override them. There is no shadow or ephemeral agent.
The nearest vehicle is the static `ChatProfile`'s one inline skill, written to `.claude/skills/<name>/SKILL.md`
(`app/chat/workdir.py:1169`).

**Store.**
- `POST /api/store/entities/from-markdown` creates an entity and `PUT …/{id}/from-markdown` revises one.
  Both go through `create_entity`/`update_entity`: quota, inline guardrails, then an LLM guardrail review
  in background tasks.
- A revision lands at `versions/v<N+1>`. Installers keep the approved version until review promotes the
  new one.
- `publisher_kind='organization'` is admin-only.
- In-process callers already invoke the handlers with a `user` dict, `request` and `background_tasks`
  (`app/api/agents_admin.py:1942`, `app/api/agent_templates.py:709`).
- A Store skill reaches agents by per-user install, or by auto-install for members of a group granted at the
  `required` tier.

**Marketplace.**
- Nothing in Agnes writes to a marketplace repository: no push, no branch, no GitHub/GitLab/Bitbucket PR API.
- The Marketplace Token is a clone credential, and nothing records whether it can write.
- Agnes's own git server refuses `receive-pack`.

## Design

### 1. The shadow agent

The shadow agent is a check session, not a stored profile.

- **Base.** A check attempt for a skill proposal runs the instance's default agent as the check-runner
  user, the same base memory checks use.
- **Candidate arm.** It adds the candidate skill.
- **Baseline arm.** For an `update` target it adds the target skill's current text; for a `new` target it
  adds nothing.

No `agents` row is created, so a draft skill can never reach a person's session or appear in the agents
list.

- **Mechanism.** A sibling of `render_check_session_rules`, `render_check_session_skills(session)`, called
  at the same three spawn seams.
  - It looks the attempt up by session id. When the evaluation's proposal is a skill proposal, it returns
    `{".claude/skills/<slug>/SKILL.md": text}` for the arm.
  - It stamps `overlay_fingerprint` (sha256 of the text) on the attempt through `mark_materialised`.
  - The candidate arm already fails without the fingerprint, so a skill that did not land is never
    scored.
  - Memory rules render unchanged for both arms: the baseline bundle with no overlay, which
    `check_delivery_for_session` gains for `target_kind='skill'`.
- **Update targets.** When the target skill is also delivered as a plugin, the session's marketplace payload
  leaves that one skill out for check sessions. Then each arm sees exactly one version.
- **Out of scope here.** Shadowing a named agent profile (its instructions and model) waits for the
  prompts loop, which needs it anyway (`docs/superpowers/specs/2026-10-22-prompts-as-a-loop-target-design.md`
  on its own branch). A finding whose evidence ran mostly on one named agent is still checked on the default
  agent, and the proposal says so.

### 2. Skill checks

- **Drafting.** `src/session_analysis/skill_checks.py` drafts at most two checks per proposal, using the
  existing extractor and `llm_context(workload="corporate_memory", purpose="memory_check_draft")`, so the
  cost lands in the same budget. Inputs:
  - the Topic's name and description;
  - up to five failed-conversation facets (`task_label`, `task_summary`, `improvement_suggestion`) from the
    finding's evidence;
  - the candidate skill's description, never its body. The rubric then judges the task, not the skill's
    own wording.
- **Each check** is a question (a task phrased like the Topic's real requests) and a rubric of two to four
  criteria a good answer meets.
- **Privacy filters,** the same as SA2-13's drafter:
  - the data is fenced in BEGIN/END blocks and the rules live in `system`;
  - `redact_contact_details` runs on every output field;
  - the eight-word copy filter runs against the facet text;
  - the prompt forbids names of people, customers or companies, and conversation identifiers.
  - A check that fails a filter is dropped, and a proposal left with no check finishes `no_checks`.
- **Expectations.** A new `rubric` key in `CheckExpect` (`src/corporate_memory/check_expect.py`). The
  `expectations` column is JSONB, so this needs no migration.
- **Grading.** A `RubricJudge` beside `ClaimJudge` (`check_judge.py`), built from the same configured judge
  extractor. It sees the question, the answer and a short list of the tool calls made. It returns one
  verdict per criterion, and the attempt passes only when every criterion is met.
  - It reuses `JUDGE_TRIES`, timeouts and `JudgeError`.
  - Its calls are tagged `memory_check_grade`, inside the budget.
- **Regression.**
  - For an `update`, the target skill's own active checks (from an earlier applied skill proposal), up to
    two.
  - For any skill, the active checks of up to two memory items nearest the skill's description, through
    the existing `_regression_checks` with the skill's description as the query.
  - This is how "a candidate that loses a known pass" is caught.
- **Scoring.** Unchanged: `score_evaluation` with the configured margin.
  - **Verified:** the candidate passes clearly more often.
  - **No clear gain:** it gains, but by less than the margin.
  - **Failed:** a check got worse.
  - **Couldn't check:** no checks, budget or errors.
- **The runner.** `CHECKED_TARGET_KINDS` becomes `checked_target_kinds()`, which includes `skill` only while
  the new switch is on. Proposals created while it is off stay `unverified` as today, and the existing
  re-check route requeues them.
  - Claim order puts memory proposals first, so skill checks spend only budget memory left.
  - `evaluate_proposal` branches on `target_kind` in exactly two places: drafting and the judge.
- **Never applied automatically.** `_close` calls `auto_apply_if_allowed` on a verified result. That
  function returns `None` for every non-memory kind before it reaches the policy. This is the same guard
  for every future kind, and the security test below covers it.

### 3. Approve and apply

- **Approve** stays admin-only (`_reject_skill`'s curator refusal holds). A route-level `apply_skill` in
  `app/api/memory_review.py` handles a skill approval, because the Store write needs the admin's `user`,
  the `request` and `background_tasks` (`decide` is a synchronous transaction).
- **Approve is refused when:**
  - the proposal is still queued or checking: `409 skill_checks_running`;
  - its checks failed: `409 skill_check_failed`, so a candidate that lost a known pass can only be
    rejected;
  - the switch is off: `409 skill_apply_unavailable`, as today.
- **Approve is allowed** for verified, no clear gain and couldn't check. The verdict is shown beside the
  button, as it is for memory.
- **Apply to the Store** (R1's recommendation):
  - **`new`:** `create_entity_from_markdown(type="skill", publisher_kind="organization", access="private")`
    as the approving admin, then `set_shares` to the groups the admin chose (R2). The SKILL.md is built from
    name, description and body by the same writer the Store export uses.
  - **`update` of a Store skill:** `update_entity_from_markdown` on the target entity. It lands as a pending
    revision, and installers keep the approved version until guardrail review promotes it.
    `409 prior_version_pending` comes back as `409 skill_target_pending`.
  - **`update` of a curated-marketplace skill:** no automated write. Approval records the decision and the
    page shows the SKILL.md with its repository path for the marketplace's maintainers to apply.
    The proposal closes as `approved_manual`, a reason inside `applied`, not a new status.
- **Recording.** The payload gains `applied: {destination, entity_id, version, submission_status, groups}`
  and `target_id` becomes `store:<entity_id>`.
  - The proposal moves to `applied` only after the Store call returns.
  - A Store refusal (quota, inline guardrail) leaves the proposal open, with the refusal shown.
  - A later `blocked_llm` from guardrail review is read live from `store_submissions` and shown on the
    proposal ("Store review blocked it"). It is not copied.
- **Audit.** The existing `memory_proposal.decide` audit row gains `destination` and `entity_id`. The Store
  write audits itself.
- **Lineage.** M13's `memory_item_links` takes `target_kind='skill'` without change (spec §3.6).

### 4. Rollout switch

`session_analysis_skill_apply`: `purpose="rollout"`, `default=False`, `issue=4330`,
`introduced="2026-10-22"`, `config_keys=("session_analysis","skill_proposals","apply")`, live,
Postgres-only.

It gates two things: skill proposals joining the check queue, and approve-and-apply. It needs
`session_analysis_skill_proposals` on and `corporate_memory_v2` configured, because the check budget lives
there. With it off, today's behaviour holds exactly.

### 5. Surfaces

| Surface | Change |
|---|---|
| REST | `PATCH /api/memory/proposals/{id}` approve body gains `groups: list[str]` (skill only); 409 codes above. Proposal summary's `skill` gains `checks` (verdict, rates), `applied` and `store_review`. No new route. |
| Web | Improvement page skill section: the check verdict, an **Approve and publish** button with a group picker, the Store review state after apply, and the manual hand-off view for marketplace targets. Existing React pattern (`proposal-sections.tsx`), no new archetype. |
| CLI | `agnes admin memory proposals decide` passes `--group` for a skill approval; `show` prints checks and applied state. |
| MCP | None. Skill proposals are admin-only and have no MCP read today. |
| Docs | `docs/session-analysis.md` (skill checks, apply), `app/user_docs/admin-guide.md`, `docs/feature-flags.md`, `docs/api-reference.md`, the `GLOSSARY.md` Skill Proposal entry ("until skill checks exist…" goes), `changelog.d/sa2-14-skill-checks-and-apply.md`. |
| C4 | Worker → Store relationship for apply; check runner → shadow session. |

### 6. Migration

None expected. Everything new lives in JSONB (`improvement_proposals.payload`,
`memory_checks.expectations`) or in existing columns (`memory_check_attempts.overlay_fingerprint`). If the
build finds one is needed, it is reported before it is queued.

### 7. Tests (named exceptions only)

- **Security (exception 2):**
  - `auto_apply_if_allowed` never applies a skill proposal, even verified with an `auto` policy;
  - an injected facet cannot change a drafted check's rules or carry a name through the filters.
- **Non-obvious logic (exception 3):**
  - the arm → skill text mapping, including the update-target exclusion;
  - `checked_target_kinds()` under the switch;
  - the approve refusal matrix.
- **Basic coverage** of the changed route through `shared_app`: one approve that publishes to the Store,
  one refusal (`skill_check_failed`), one boundary (`skill_target_pending`).

Verification by running: a local instance with the switch on and a seeded low-success finding. Watch one
evaluation run both arms on the local stub engine (no paid runs), approve it, and see the Store entity
pending review.

### 8. Order of work

1. `checked_target_kinds()`, the switch, the auto-apply guard.
2. `render_check_session_skills` at the three seams, plus `check_delivery_for_session` for skill.
3. Check drafting, `rubric`, `RubricJudge`, regression selection.
4. `apply_skill` and the refusals; payload and audit.
5. Web, CLI, docs, glossary, changelog, C4.
6. Local end-to-end run; `/agnes-review --adversarial`; the PR stays draft while its base is not `main`.

## Rulings

Sent to the brain coordinator in plain language on 2026-10-22.

| # | Ruling | Recommendation |
|---|---|---|
| R1 | Where an approved skill goes | Store for new skills and Store updates; marketplace updates are a manual hand-off until a write-capable credential flow exists |
| R2 | Who receives a published skill | The approving admin picks the groups each time; no default |
| R2a | Whether a published skill is listed in the Store for everyone | Yes: an organisation item, listed only after the Store's review approves it, installed only for the chosen groups (ruled 2026-10-23) |

Settled as conservative defaults (reopen if wrong):
- the shadow is the default agent; named-agent shadowing comes with the prompts loop;
- skill checks share the daily check budget, with memory first;
- a failed check makes the proposal reject-only;
- one rollout switch for checks and apply;
- no migration.

## As built

Where the build differs from the plan above:

- **The shadow delivery reuses the draft-skill preview path.** It does not add new writers at the three spawn
  seams: `ChatManager` writes the arm's skill with `materialize_preview_skill`, and both chat engines carry
  it. The rules render stamps the fingerprint through `CheckDelivery.skill_fingerprint`.
- **No exclusion of a plugin copy for update targets.** When the check-runner user already receives the old
  skill through a plugin, both arms carry it, and the candidate arm also has the new version. This biases
  toward *no clear gain*, never toward a false *verified*.
- **No skill-own regression checks yet.** No applied skill has checks yet, so regression uses the nearest
  memory items only.
- **The Store's safety review runs before anything is created.** Apply first runs a dry run with the LLM
  review and refuses with `409 skill_store_blocked`, writing nothing. The real create then reuses the
  pre-check verdict, so a granted group is never served a skill the review would block.
- **The drafter meets the Store's content floors.** A draft whose description or body is shorter than the
  instance's configured Store minimums is held as `incomplete_draft`, so it never fails at approval.
- **`target_id` is unchanged.** Where the skill went is recorded in `payload.applied`.
- **Approval holds the proposal's row lock** across the Store write and records the decision in the same
  transaction. A concurrent second approval waits, then finds the proposal decided.

