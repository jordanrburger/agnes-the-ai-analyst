# Workflows

A workflow is a process written down as data: a goal, a trigger, bindings (the
agents, people, channels and projects it uses) and steps. Agnes checks it before
it can run, stores it as an [Artifact](artifacts.md) and, in later releases,
runs it with the rights of one named person. Agents decide freely inside a step;
the shape of the process, the goal and everything the workflow may do outside
are written in the definition.

Off by default (`features.agent_workflows`, see [`feature-flags.md`](feature-flags.md)).
Needs Artifacts and the Postgres app-state backend. The decision record is
[ADR 0016](adr/0016-workflows-are-artifacts-with-a-typed-definition.md).

## What ships in this release

The foundation: the language and its validator, the workflow Artifact kind, the
action contracts and the data model that later releases fill in. A person or an
agent can write, check, save, list and read workflows through REST, `agnes
workflow` and the `workflow_*` MCP tools. Nothing can be activated or run yet;
saving a version never makes it run.

| Surface | What it does |
|---|---|
| `GET /api/workflows/dsl`, `agnes workflow dsl`, `workflow_dsl` | The JSON Schema and the action contracts |
| `POST /api/workflows/validate`, `agnes workflow validate`, `workflow_validate` | Every problem of a definition, each with a code and a path; saves nothing |
| `POST /api/workflows`, `agnes workflow create`, `workflow_create` | Saves a new workflow as an Artifact (a person or their agent) |
| `POST /api/workflows/{id}/versions`, `agnes workflow update`, `workflow_update` | Saves a new version (an Editor); a stale `base_version` is refused with `409` |
| `GET /api/workflows`, `agnes workflow list`, `workflow_list` | The workflows you can open |
| `GET /api/workflows/{id}`, `agnes workflow show`, `workflow_show` | Versions, pause state, one version's definition and any contract drift |

While the switch is off every route answers `404 feature_disabled`, the CLI says
workflows are not turned on, and the MCP tools are hidden from the tool list.
The switch is read on every request, so turning it off during an operation stops
the next call.

## The language, version 1

A definition is YAML or JSON. The versioned JSON Schema is
`urn:agnes:workflow:v1` (`GET /api/workflows/dsl`); the validator adds the
checks a schema cannot express. Control constructs are named as in CNCF
Serverless Workflow 1.0 so import and export can follow.

| Part | Meaning |
|---|---|
| `workflow`, `goal` | The name and the one sentence the workflow always heads for |
| `trigger` | `manual`, or `schedule: every <N>m\|h` (at least 15 minutes) or `cron <5 fields>` |
| `bindings` | Named links to an `agent`, `person`, `slack_channel`, `linear_project`, `linear_issue`, `email`, `phone`, `artifact` or `connection` |
| `consents` | Permissions other people give the workflow to use their own connection |
| `budget` | `usd`, `tokens`, `minutes` for the whole run, nested runs included |
| `do` | An ordered list of `{name: body}` steps; names are unique and become references |
| step `agent` | A named agent works on a `task` with read-only `tools`, a typed `output_schema`, an optional `profile` and `sandbox` |
| step `call` | One outside action from the action contract registry, with `input` and an `approval` policy; `action` is accepted as an alias |
| step `retry` | On an agent step or a read-only call: `max_attempts` (1 to 3, default 1) and `backoff_seconds` (0 to 300). A failed attempt is stored as an attempt of the same step, not a new invocation; a write is never retried by the workflow |
| step `human` | A named person answers |
| step `workflow` | Another workflow of the same owner, pinned by `digest` |
| step `by` | Dedupe by a business-event key (`by`, `scope: workflow`) |
| control `switch`, `fork`, `for`, `do` | Cases with `when` and a `default`; 2 to 8 fixed branches joined when all finish; a loop with a required `max_iterations` (at most 20) |

Expressions (`when`, `while`, `dedupe_by`) are bounded: references
(`$bindings.x`, `$run.previous_success`, `$step.output.field`), literals,
`== != < <= > >=`, `and or not` and parentheses; nothing else. A reference must
name a binding, a run variable or a step that runs before it.

Rules the validator enforces beyond the schema:

- Every `call` uses a registered contract; unknown actions are refused.
- Every destination field of the contract (a channel, an issue, an artifact, a
  project) is a fixed value or a `$bindings.<name>` of the right kind. A value
  taken from a step's output, the run or an embedded reference is refused: agent
  output may fill content, never a destination.
- A write needs an explicit `approval`: `none`, `agent`, `person`,
  `agent($bindings.x)`, `person($bindings.x)` or one agent plus one person.
- An agent step may only declare `read` tools; writes go through `call` steps.
- A step `profile` narrows only. The template and the egress hosts must be ones
  the admin allows (`agents.execution`); when the agent's own profile is known,
  a number above it or a host it does not have is an error. Composition: an
  omitted value is inherited, numbers take the smaller, hosts are the
  intersection.
- Nesting is at most three levels, never as a cycle, never inside a loop, and only to a workflow
  with the same owner that the author may open, pinned by digest.
- At most 200 steps, 8 levels of nesting inside a definition, 2 nested loops, 256 KB.

`version` and `owner` in a definition are accepted and ignored with a warning:
the version number and the owner are set by Agnes. Output schemas may use a
short notation (`{problem: bool, severity: [low, medium, high], quotes: [string]}`)
that is stored as JSON Schema.

## Action contracts

A tool is admitted to `call` only through a reviewed contract that states its
effect (`read` or `write`), whose credentials it uses, every destination field,
the accepted input, the output schema and its retry class. The contract's
fingerprint is stored with each saved version; `workflow show` reports a
version whose contract has since changed or disappeared as drift, and later
releases refuse to activate or dispatch it.

| Contract | Effect | Retry | Destination |
|---|---|---|---|
| `linear.read_issues`, `linear.read_comments` | read | safe | `project` |
| `linear.create_comment` | write | once | `issue` |
| `slack.post_message` | write | once | `channel` |
| `artifact.update` | write | keyed | `artifact` |
| `agent.start` | write | once | `agent`; written as an `agent` step |

Retry classes: `safe` reads may be retried; `keyed` writes carry a key the
service honours; `once` writes get at most one attempt, and a lost reply is an
unknown outcome that a person or a reconciliation settles.

## Contracts of the data model

The tables exist in one Alembic revision (`0403_agent_workflows`); the engine,
approval, consent and activation surfaces that use them arrive in later
releases. The rules below are what those releases rely on and what the
repositories already enforce.

1. **Canonical definition.** `workflow_versions` holds the validated, normalized
   definition and its `sha256:` digest per `(artifact_id, version_number)`. The
   row is written inside the transaction that finalizes the Artifact version
   (`ArtifactsService`), so a version exists in both or in neither. The
   artifact's head never selects what runs; an activation pins a version.
2. **Artifact lifecycle.** Deleting a version, or purging the artifact, is
   refused while any activation references it (`ON DELETE RESTRICT` backs the
   check). Trashing pauses the workflow; restoring does not resume it. A
   generic ownership transfer sets the new owner, bumps the authority epoch and
   pauses in the same transaction. An Editor's new version never activates.
3. **Authority.** `workflows.authority_epoch` moves on ownership transfer and on
   every consent granted or revoked. An activation records the epoch it was
   confirmed at and is valid only while it still equals the workflow's. Each
   operation will bind one credential subject and one consent; owner,
   initiator, credential subject and approver are stored separately.
4. **Identity.** A root run has `id = root_run_id`; a nested run carries
   `parent_run_id`, the parent invocation key and a depth of at most 3 (a
   `CHECK`). A schedule slot is deduplicated by `(activation, trigger_kind,
   trigger_key)` and a nested run by `(parent_run, invocation_key)`. A logical
   invocation is `(root_run_id, invocation_key)` where the key spells the nested
   path, branch, iteration and action occurrence; it is unique, and planning it
   again with a different payload hash or destination digest is a conflict, not a
   new send. Attempts are separate rows, numbered per invocation. Step runs are
   unique per `(run, step_path, branch, iteration)`; decisions and outputs are
   written once, before successors are scheduled.
5. **Approvals.** Their own table, bound to the invocation, the canonical
   payload hash, the evidence and policy digests, the authority epoch and an
   expiry, with an assignee or owner routing (the owner and active deputies). A
   `person` approval is decided by a person and an `agent` approval by an
   agent. One open approval exists per invocation stage. Consuming one is a
   single conditional update: it succeeds once, for the same invocation, payload
   hash and epoch, before expiry. The Inbox is a projection of pending rows.
6. **Receipts.** Dispatch authorization is the linearization point. Claiming an
   attempt runs in one transaction that locks the invocation, shares the run and
   workflow rows, and checks: the run is `running` and not cancelled (the root
   too), the workflow is not paused, the run's epoch equals the workflow's, the
   activation is still active, a test run never writes, no attempt is in flight,
   attempts remain (an unkeyed write has exactly one), and every required
   approval is consumed in that same transaction. A cancel request updates the
   run rows, so a claim either happens before it or sees it. The attempt then
   moves claimed, sent, and ends accepted, rejected or unknown; the receipt keeps
   an append-only history, and an unknown outcome is settled only by an explicit
   reconciliation (`reconciled_accepted` or `reconciled_not_sent`).
7. **Budget.** One reservation row per model call, approver or child, under the
   root-run lock: a reservation is refused when settled amounts plus
   outstanding reservations plus the new upper bound would pass the root run's
   cap. Uncertain charges stay reserved. Every nested run counts against its
   root.
8. **Cross-run dedup.** `workflow_event_keys` keeps `(workflow, source,
   event_key)` with a revision and a one-shot notification claim that survives
   reruns and new activations; a changed revision (a reopened issue) can notify
   again. `workflow_cursors` keeps a monotonic observation cursor per
   `(workflow, source, scope)`.
9. **Action contracts** as above, fingerprinted per saved version.
10. **Disclosure.** The validator reports which source and destination
    pairs a definition connects. The one supported pair is a Linear project to a
    Slack channel, which needs the owner's acknowledgement recorded at
    activation; any other pair is reported as blocked. Provenance labels through
    agent output arrive with the engine.

### Locking, retention and deletion

| Thing | Rule |
|---|---|
| Activation of one workflow | Serialized by a row lock on `workflows`; the caller states the active activation it saw and the epoch, and loses with `activation_conflict` or `epoch_mismatch` otherwise; one active activation per workflow is also a unique index |
| Saving a version | Serialized by the Artifact version allocator; `require_head` refuses a stale base with `409` |
| Dispatch, cancel, approvals, nested runs, budget, consents, pause | The workflow lock, then the root-run lock, listed below |
| Budget | The root-run lock (see Lock order) |
| Version, workflow, artifact | A version that was ever activated is never deleted; a workflow that was activated is never purged; trashing only pauses |
| Runs | Retained as evidence; deleting a root run removes its whole tree (steps, invocations, attempts, receipts, approvals, reservations) by cascade. The retention period is a setting of the engine release |
| Consents, deputies | Deleted with an unactivated workflow; a revoked consent stays as a row. A deputy grant always has an end date; every deputy operation is stored with the deputy's identity and the owner is notified |
| Debugging one step | A run may name `seeded_from_run_id`; the saved outputs of its steps are read by `(run, invocation key)` so a later test run can start at one step (the engine part comes later) |

### Lock order

Two transaction-scoped advisory locks decide every ordering question; row locks taken after them need no further rule. Both use the two-key form `pg_advisory_xact_lock(class, hashtext(key))`, whose key space is disjoint from the one-key form: class `0x5746574B` ("WFWK") for the workflow lock and `0x57465254` ("WFRT") for the root-run lock.

1. **Workflow lock**, keyed by the workflow's artifact id. Every write that changes a workflow's authority or definition state takes it first: consent grant and revoke, activation and its retirement, pause, ownership handover and epoch bumps (so also the trash hook), and starting a root run and creating a nested run (each for the workflow it runs).
2. **Root-run lock**, keyed by the root run id. Every write anywhere in a run tree takes it first: cancel, nested-run creation, step-run writes, run transitions, invocation planning, claim, mark-sent, record-result, reconcile, approval request, decision, expiry and cancellation, and budget reserve, settle, mark-unknown and release.

An operation that needs both takes the workflow lock first and the root-run lock second. After its lock an operation may take row locks freely: a claim shares the workflow rows of its parent chain so a pause or an epoch bump either happens before it or waits for it, and it consumes only the approvals named for the invocation being claimed, in sorted id order. Expiry processes one root per transaction in sorted order. Reads take no locks.

## Call actions and approvals

A `call` step is run by an action executor per contract (`src/workflows/actions/`). Planning renders the input,
refuses unknown or empty fields, re-checks that every destination is the fixed value or the binding fixed at
activation (a value taken from a step's output is refused), finds the workflow's `connection` binding for the
provider, enforces the disclosure rule against the pinned definition and calls `authorize_operation`; the
engine then plans the invocation and claims, sends and records the receipt. Sending re-runs the planning and
refuses when anything changed. Linear and Slack go through the connected MCP source with the credential
subject the authority decision names; `artifact.update` goes through `ArtifactsService` as that subject and
tags its version note with the invocation so a keyed resend finds the version it already wrote.

Disclosure at dispatch: every write to an audience is checked against the pinned definition. A source and
destination pair that is not Linear project to Slack channel blocks; the supported pair needs an
acknowledgement recorded at activation.

Approvals: `none` asks nobody and the checks still run. `agent($bindings.x)` opens an approval, starts a
tool-less approver run of the named agent with a fixed policy text (`approver-policy-1`) that sees only the
canonical action, destination, evidence digests and policy, treats the payload as untrusted, and answers allow
or deny with a reason; anything malformed or failed denies. A denial stops the action and tells the owner.
`person` approvals are decided in the web app by the named person, or by the owner or an active deputy when
the approval is owner-routed; the decision names the `payload_hash` the person reviewed. A stage opens only
after the previous one approved. The Inbox item is a projection of pending approval rows, with the exact
content taken from the waiting step. Approving and rejecting are interactive-session only on purpose.

Settings (`/admin/server-config`, read on every use): `workflows.approval_ttl_hours` (default 72, 1 to 720) is how
long an approval stays open; `workflows.approver_budget_usd` (default 0.05) is the most one approver check may
cost. The cost bound counts one input token per byte of the approver's whole request, plus fixed framing, at the
approver agent's model price; a longer action is denied without asking. The reservation is settled at the usage
the model reports; when the provider reports none, or the model has no known price, it stays an uncertain
charge (still counted) and no estimate is ever written as actual.

Decisions worth knowing:

- An approval is approved or rejected, never edited. To change content, reject it and fix the definition.
- A rejection reason is not stored on the approval (the table has no free field): it goes in the owner's
  notification, and an agent's reason in its run summary.
- The approver run is created for one approval and bound to it before the model is asked; only that run can
  decide the approval. The approver uses the bound agent's model and no tools.
- Optional input fields (`since`, `note`) given as an empty string count as omitted. Required fields may not be empty.
- A connection is the binding named after the provider (`linear`, `slack`) of kind `connection`; its value is
  the source's id or exact name. No other matching is done.
- A provider reply is accepted only with its success envelope (Slack `ok: true` and a `ts`, Linear a comment
  id). A refusal is rejected; anything unclear is an unknown outcome, never a success.
- An upstream failure is reported by type only, never with the raw message.
- Disclosure also follows nested workflows: every source a nested workflow reads counts as a source of the
  parent's destinations, and one that cannot be identified blocks.
- A keyed artifact resend trusts only a record written in the same transaction as the version it created
  (`workflow_event_revisions`, source `agnes:artifact.update`, keyed by the invocation); no text in a version is
  read.
- The approver uses the agent's own model (it must be a Claude model the server's provider can run, otherwise the
  check denies; `approver_agent_problem` is what readiness should flag) and the agent's system prompt is added
  after the fixed policy, where it can only make the check stricter. The verdict is stored on the approver run in
  the same update that finishes it, and recovery uses that stored verdict.
- Upstream failures keep the connector's scrubbed diagnosis (error class, HTTP status, scrubbed message).
- A nested workflow that fails validation or calls a contract that no longer exists is an unidentifiable source.
- Upstream tool names: Linear `list_issues`, `list_comments`, `save_comment`; Slack `slack_send_message`.

## Not built yet

Activation and the readiness check, consent and deputy management, the workflow watcher, the web
pages and the designer agent's skill. They land one release at a time behind the
same switch.
