# Workflows

A workflow is a process written down as data: a goal, a trigger, bindings (the
agents, people, channels and projects it uses) and steps. Agnes checks it before
it can run, stores it as an [Artifact](artifacts.md) and, in later
releases, runs it with the rights of one named person. Agents decide freely inside a step;
the shape of the process, the goal and everything the workflow may do outside
are written in the definition.

Off by default (`features.agent_workflows`, see [`feature-flags.md`](feature-flags.md)).
Needs Artifacts and the Postgres app-state backend. The decision record is
[ADR 0016](adr/0016-workflows-are-artifacts-with-a-typed-definition.md).

## What ships in this release

The foundation: the language and its validator, the workflow Artifact kind, the
action contracts and the data model that later releases fill in. A person or an
agent can write, check, save, list and read workflows through REST, `agnes
workflow` and the `workflow_*` MCP tools. The owner can check readiness and activate
a version (see Authority below); nothing runs yet, and saving a version never
makes it run or activates it.

| Surface | What it does |
|---|---|
| `GET /api/workflows/dsl`, `agnes workflow dsl`, `workflow_dsl` | The JSON Schema and the action contracts |
| `POST /api/workflows/validate`, `agnes workflow validate`, `workflow_validate` | Every problem of a definition, each with a code and a path; saves nothing |
| `POST /api/workflows/bpmn-drafts`, `agnes workflow import-bpmn`, `workflow_import_bpmn` | Converts a BPMN 2.0 file into a draft and a report of what each element became; saves nothing |
| `POST /api/workflows`, `agnes workflow create`, `workflow_create` | Saves a new workflow as an Artifact (a person or their agent) |
| `POST /api/workflows/{id}/versions`, `agnes workflow update`, `workflow_update` | Saves a new version (an Editor); a stale `base_version` is refused with `409` |
| `GET /api/workflows`, `agnes workflow list`, `workflow_list` | The workflows you can open |
| `GET /api/workflows/{id}`, `agnes workflow show`, `workflow_show` | Versions, pause state, one version's definition and any contract drift |

The `workflow-designer` built-in plugin (skill and a Linear-watch example in
`src/_builtin_marketplace/plugins/workflow-designer/`) teaches an agent to
interview, write, validate and save a draft; it is listed only while the switch
is on, and its trigger description carries the offer ("Shall I make this a
workflow?"). An agent never saves without the user's yes and never
activates.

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

## Importing a BPMN file

`POST /api/workflows/bpmn-drafts` (`agnes workflow import-bpmn FILE`, `workflow_import_bpmn`) reads a BPMN 2.0
file and answers with a **draft** definition, a **report** of every element and the validator's verdict on the
draft. It saves nothing; the person reviews the draft and saves it through the normal create path. Any signed-in
person may use it while the switch is on.

The file is untrusted. `src/workflows/bpmn.py` parses it with `defusedxml` (no DTD, no entities, no external
references, nothing is fetched), refuses a file over 1 MB, nested over 40 levels, with over 5000 elements, more than 50 attributes on an element, or names and namespaces over 100 characters (checked before the XML is parsed, so namespace expansion cannot exhaust memory), and
replaces every `$` in imported text so a diagram label can never become a reference.

| BPMN | Becomes |
|---|---|
| User, manual and plain task | `human` step; the person binding is proposed per lane |
| Service, script, send and business-rule task | `agent` step placeholder; the designer picks an agent or replaces it with a `call`. A script body is never copied |
| Exclusive gateway | An `agent` step that picks a labelled path (the flow conditions are copied into its task text, never evaluated), then a `switch`; the gateway's default flow is the `default` case |
| Parallel gateway; several unconditioned flows out of one element | `fork`, joined when all finish (at most 8 branches) |
| Inclusive, event-based and complex gateway | Approximated as an exclusive choice and reported: an inclusive gateway runs one path, not all matching ones |
| Sub-process | An inline `do` group; an event sub-process is not carried |
| Standard loop with `loopMaximum`, multi-instance with a numeric cardinality | `for` with `max_iterations` (capped at 20) and `while: true`; the loop condition is not carried |
| A cycle in the graph, a loop without a maximum | Not carried: the back edge is cut and reported, the steps run once |
| Timer, message, signal and link events, boundary events, receive task, call activity | Not carried, each with its reason; the flow continues past catch events |
| Timer start event | Not carried: the draft is `trigger: manual` |
| Lanes | One `person_<lane>` and `agent_<lane>` binding proposal per lane that holds a carried step |
| A condition on a single outgoing flow | A deciding `agent` step and a one-case `switch` (no match ends the workflow), reported |
| A path that ends the process after steps, while other paths go on | Left out of the switch when no default exists (no match ends the workflow) and reported; the steps on it are not carried |
| Several flows meeting at a node that is not a parallel join after a fork (or a parallel join after an exclusive choice) | Carried as the draft allows and reported as approximated |
| Assignees (`potentialOwner`, `performer`, modeller `assignee` attributes), extension elements, documentation that is not copied | Listed in the element's reason and, for assignees, as `hints` on the binding proposal; never applied |
| Annotations, data objects, pools, message flows and definition-level messages, signals and errors | Ignored, each listed with a reason |

Every binding in the draft holds the placeholder `unassigned`; the report lists each one with the steps that use it
(`bindings_to_fill`). The draft validates as written, so the owner must replace those placeholders before the
workflow does anything useful.

### Presenting the report (designer agent)

1. Say how many elements were `mapped`, `approximated`, `not_carried` and `ignored` (`report.summary`).
2. Go through every `approximated` and `not_carried` element in the order of the report. For each, name it as the
   diagram does (`name`), say what it became (`became`) or why it was left out (`reason`), and ask the person what
   they want: accept, replace by a step of another kind, add a `for` loop with a limit, or drop it. Do not decide
   silently and do not skip an element because it looks minor.
3. Ask who or which agent fills each binding in `bindings_to_fill`. A person binding names a person; an agent binding
   names one of the owner's agents.
4. Apply the answers to `draft`, check it with `workflow_validate` and only then save it with `workflow_create`.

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
10. **Reduced view.** A deputy who cannot open the workflow as an Artifact gets only the verdict and the check codes from the readiness check, and no consent list.

**Mutating tools.** For a write contract, readiness, `authorize_operation` and the claim require that the credential subject holds the mutating grant of the passthrough tool the contract maps to (the registry tool whose name matches the contract); a tool not in the registry is not checked.

**Pinned consents.** Activation re-checks, under the workflow lock, that every consent it pins is still live (`clock_timestamp()`). Readiness compares a consent's output restriction with the definition's fixed destination values.

**Disclosure.** The validator reports which source and destination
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

## The engine

A run is one root run (plus nested runs sharing its root) driven by the durable job queue: the job kind `workflow-run` holds the run's coordinator, `workflow-sweep` (every minute, from the scheduler) starts due schedule slots, expires approvals and wakes open runs. Neither uses the legacy scheduler path. A coordinator pass (a tick) walks the saved definition from the top; every finished step is read back from its saved row, every control decision (the chosen switch case, a loop's list, a while check) is saved before its successors are scheduled, so a restarted pass repeats nothing.

| Part | Rule |
|---|---|
| Fence | Every write of a tick (steps, run states, invocation planning, child runs, claims, send marks, receipts, event observation, budget reservations and approval cancellation) checks, in the same transaction, after the root-run lock and against the wall clock, that its job's lease is still held. A worker whose lease expired gets `lease_lost` and stops. |
| Orphans | At the start of a tick, an attempt left `claimed` by a lost worker is closed as rejected (nothing was sent); one left `sent` is closed as unknown for a write (never retried, reconcile it) and as rejected for a read. |
| Effects | A `call` step goes plan, claim, mark sent, send, receipt through the dispatch API. The claim re-checks cancel, pause, epoch and approvals; the receipt and the step's result are written in one transaction. A send that raises is unknown for a write and rejected for a read. A keyed write may resend after a definite refusal with the same key and never consumes its approval again. |
| Authority | The executor builds the authority operation (it knows the contract) and answers `authorize(plan, ctx)`; the engine asks right before planning and again before every claim, and before an agent starts. A missing, empty or failing answer blocks the step as `authority_unavailable`; a denial or `ActionBlocked` blocks it with the reason. The credential subject and consent are stored on the invocation. |
| Retry | `retry` on an agent step or a read call: a failed attempt is an attempt of the same step, with `backoff_seconds` between attempts. Executors must treat `run` and `send` as idempotent for one invocation key and attempt. |
| Deadlines | A step `budget.minutes` and the run's `budget.minutes` are durable: they are checked on every tick, so a restart does not extend them. |
| Wake | A waiting run returns a wake time to the queue; the sweep also wakes every open run each minute, so a lost wake delays a run by at most a minute. |
| Switch off | A running run becomes `blocked` and sends nothing; turning the switch on resumes it. Cancel and inspect keep working. |
| Cancel | `request_cancel` marks the whole tree. The next tick asks agent executors to stop, cancels open approvals and settles reservations (released only when every executor confirmed it stopped, otherwise kept as unknown and counted), and only then finishes every run, step and planned invocation. A crash in between repeats the cleanup. A cancel that arrives while a step finishes wins: no step or run reaches `succeeded` or `failed` once a cancel is pending. A failed run stops its other open steps the same way. An attempt in flight is unknown. |
| Resume | A run in `waiting_for_approval`, `blocked` or `outcome_unknown` returns to `running` when ticked again, nested runs included. The sweep wakes an `outcome_unknown` run only after one of its actions was reconciled. |
| Event dedup | `dedupe_by` claims the notification of every key inside the claim transaction, before the send, so two runs cannot both send; a definite refusal gives the claim back, a lost reply keeps it and the step unknown. |

Step kinds: `switch` takes the first case whose `when` holds, else `default`; `default: end` or no match ends the workflow successfully. `fork` runs its branches and joins only when all succeeded; a failed branch stops further steps in the others. `for` takes a list (more items than `max_iterations` fails the loop) or a `while` check (stops at the limit). A `workflow` step runs the pinned child as a nested run of the same root and returns the child's top-level step outputs; its input is read as `$run.input`. `by` records business-event keys; `dedupe_by` on a call skips it once every key was notified, and the notification is claimed in the same transaction as the receipt. `checks` that are expressions are evaluated; other check text is recorded as unverified.

A test run reads live and never writes: a write step gets a simulated receipt (`label: simulated`, payload and destination digests) saved in the step, and no invocation. `from_step` with `seed_run_id` seeds every step before it from the saved run's outputs (same version only); the start step is kept in the run's trigger key. Seeding is checked again on each tick (the starter must still be an Editor).

The executor protocol lives in `src/workflows/engine/executors.py`: `StepExecutor` (agent, human), `ActionExecutor` (plan, send, simulate for `call`), `ApprovalGate`, and a registry. With nothing installed the engine blocks the step instead of guessing; with no approval gate a step that needs approval waits.

Runs end `succeeded`, `failed`, `rejected` (an approval was refused or expired), `cancelled`, or stop in `blocked`, `waiting_for_approval` or `outcome_unknown` until someone acts.

## Agent steps

An `agent` step is run by the agent executor (`src/workflows/agent_steps.py`). Each attempt of a step is one governed agent run.

**Before anything starts.** The engine asks the executor for the authority decision (`authorize(ctx)`, an `agent.start` operation for the step name) and launches with the credential subject and the narrowed `limits` it returns. The executor then blocks the step, before reserving anything, when:

- the agent is gone, belongs to someone else, is paused, or its configuration digest differs from the one pinned at activation (the activation's snapshot);
- the limits ask for an egress allow-list, a sandbox template without an image or not allowed, or the chat provider cannot confine the session;
- a declared read tool cannot be resolved (below).

**Launch.** It reserves the step's budget bound on the root run and enqueues the existing `agent_response` job with the step's claim. The bound is the smallest of the granted `run_budget_usd`, the step's `budget.usd` and the instance ceiling. The job key is `wfstep:<root run>:<run>:<invocation>:<attempt>`, so two runs never share a job, and retrying a tick never launches twice. The reservation is found again by the same marker. At dispatch the worker intersects the stored claim with the agent's current limits and the instance ceilings, and refuses a changed digest, so a restriction tightened while the job waited applies.

**Result.** The agent returns JSON for the step's `output_schema`; the engine validates it before any successor is scheduled, and an invalid answer is a failed attempt that the step's `retry` policy may repeat. A reservation is settled only when the agent session is confirmed finished (completed, or a cancel confirmed, not merely requested). It is then settled at the largest of the reserved bound, the shared session spend counter and the durable ledger total, so never below the bound: nothing signals that the counter or the ledger is complete, and counting too much is the safe direction. This over-counts a step that spent less than its bound. Until the session is finished the reservation stays uncertain at the bound, and when the run ends, fails or is cancelled the engine applies the same rule once more to each uncertain agent reservation of the run. A session that never started settles at zero. The broker caps a session at the lower of the claim's bound and the agent's current `run_budget_usd` using recorded spend before each completion, bounded also by the current instance ceiling. A single completion can overshoot the bound; that overshoot is recorded, not hidden. The run's outcome record carries a provenance label (the step, its read tools and their source labels) for the disclosure checks. A reservation left unknown by a cancel is settled the same way by the workflow sweep once the agent session is confirmed finished, even after the run has ended. A completion already in flight when the reserved bound is reached can still finish, so a step can overspend its bound by at most one in-flight completion, and that overspend is settled at its actual cost.

**Confinement.** The session runs with the profile `workflow-step`, a stricter form of the action-mode confinement: no shell, files, web, delegation or wallet tools, and no `data_apps`, source-control or `foundation_mcp` tickets. The claim lives on the session row, written by the server; the broker never takes a client flag. On every broker call (`require_broker_ticket`) and every connected-tool call the claim is checked against the database: the `agent_workflows` switch is on; the run, its root run and every ancestor run's workflow are running, not cancelled, not paused, at the epoch the run started with and on an active activation; and the step still has this attempt open. Only the `main` and `mcp` legs are served, `/agnes-api` replays and `/agnes-foundation` are refused as in action mode. A connected tool is callable only if it is in the claim, not mutating, and listed in the agent's current action policy. An agent without an action policy, or with an emptied one, has no tools in a workflow step, as in action mode. Where the agent's policy fixes or limits an argument, that rule still holds. Where the contract declares a destination (a project) the tool is pinned to the value in the step's input on the upstream tool's real argument (`project` for `list_issues`, `projectId` for `list_comments`), and the other parent selectors of `list_comments` (`issueId`, `documentId`, `milestoneId`, `initiativeId`, `statusUpdateId`, `statusUpdateType`) may not be set. The broker reads the session once per request, together with the step's liveness, and passes the session to the replayed tool call, and the check that runs immediately before the tool is called reads the step's liveness again instead of trusting the earlier result; if that read fails the request fails as it always did, and sessions that are not workflow steps take no extra lookup.

**Tools.** A read contract named in a step's `tools` reaches a connected MCP tool through the contract registry. Each read contract declares its upstream tool name (`linear.read_issues` is `list_issues`, `linear.read_comments` is `list_comments`). The step may call the registered, enabled tool of that name with a read-only hint and no write effect on the connection the activation pinned for the contract's provider (exact source id), and only if that connection signs in with each person's own account. Anything else blocks the step. A tool registry entry needs its read-only hint set (`agnes admin mcp tool update`) before a step can use it.

The agent's instructions are read at the moment the configuration digest is verified and stored in the claim; the sandbox uses only those. The digest is checked again at dispatch. The digest function belongs to the authority slice (`src.workflows.rights`); if it cannot be loaded the step is blocked and a dispatched job is refused. For an agent whose instructions come from an artifact, the digest includes the artifact id, version and content hash, so editing that artifact blocks the step with a reactivation notice until the workflow is activated again.

## Not built yet

Approval, agent and call executors (the next release plugs into the protocol above), the approval surfaces, the workflow watcher and the web pages. They land one release at a time behind the
same switch.

## Authority: readiness, activation, consents, deputies, handover

| Surface | What it does |
|---|---|
| `GET /api/workflows/{id}/readiness`, `agnes workflow readiness`, `workflow_readiness` | The readiness check (owner, deputies; an agent only inside its intersection and without live probes) |
| `POST .../activation`, `agnes workflow activate`, `workflow_activate` | Activates a version (the owner, as a person with their own session or token; never a chat or agent credential) |
| `DELETE .../activation`, `POST .../pause`, `POST .../resume` | Retire the activation; pause; resume (owner, or a deputy for pauses the owner or a failure limit set) |
| `GET`/`POST .../consents`, `DELETE .../consents/{id}` | List, lend your own connection, withdraw |
| `GET .../deputies`, `PUT`/`DELETE .../deputies/{user}` | Name a deputy until an end date, end the grant, read what deputies did |
| `POST .../handover` | The owner hands the workflow to another person |

Deactivating, pausing and withdrawing a consent only reduce authority and keep working while the switch is off; everything else answers `404 feature_disabled`.

**Readiness check.** No model is called. Local checks: the definition validates again and still has its digest, no action contract drifted, the owner is active and the workflow not paused, `budget.usd` is set, bindings resolve (people exist, artifacts are changeable, connections available), agents exist and are ready, step profiles can be enforced (a per-step `egress_allow`, an unmapped sandbox template or `network: none` while sandboxes have open internet are red), every consent the definition asks for is given and covers the operations, outputs and destinations, nested workflows are active at their pinned digest and ready, and every disclosure pair is either acknowledged by the owner or, if unsupported, blocked. A connection a consenter lends is not required of the owner. Live checks: one per connection with an 8 second timeout, four at a time, twelve connections and 20 seconds in all; a healthy observation under 15 minutes old of a shared source is reused, a per-user source is always probed. A probe that did not answer is `unknown` and, like `red`, blocks activation. The duration is logged and returned.

**Disclosure.** An acknowledgement id (`pair_id`) hashes the resolved source and destination values (project, channel), so changing either invalidates the owner's earlier acknowledgement.

**Activation.** Owner only. The epoch and the current activation are read before the checks and compared when the activation is written, so a consent granted or withdrawn, a handover or another activation in between fails the call with `409`. The record pins action contract fingerprints, agent ids, consents and nested activations, and a snapshot per agent step (agent configuration digest and composed profile).

**`authorize_operation`** is called right before each claim. It binds one credential subject (the owner, or the consenter when the activation pins a consent for that connection) and intersects that subject's current rights, the consent scope, the activation and the agent limits. The caller cannot choose the operation or connection: they come from the contract, and the step must declare the contract (an agent step only its read tools). `claim_attempt` always runs the same check again inside its transaction, derived from the locked invocation's stored subject, consent and contract: the subject's account, the consent's liveness (`clock_timestamp()`), that a consent pinned for the connection is the one carried, and the subject's current access to the connection (enabled, granted, connected). The permitted subject comes from the activation (the owner, or the consenter pinned for that connection) and the invocation must carry exactly that subject; the connection checked is the one pinned by id at activation, not a lookup by name. An invocation planned without a subject cannot be claimed unless its contract uses the owner's service, and the service contracts re-check their own authority at the claim (the owner's manage level on every artifact an `artifact.update` step can target; every pinned agent still ready, unpaused and unedited). Group-grant visibility and the connection's state are re-read inside the claim transaction; the artifact level check runs just before it opens, so it is not atomic with it. The executor builds the `Operation` with `step` the step name (steps inside `do`, `switch`, `fork` and `for` are found by name), `resources` only the destination values and `outputs` a field to values map.

**Consents.** Granted by the person for their own connection, only for what the definition asks; a narrower scope is accepted. Granting and withdrawing move the authority epoch, so an active workflow has to be activated again; withdrawing pauses it.

**Deputies.** Owner-managed, end date required (at most 366 days). A deputy may view, pause, resume, rerun a failed run, resolve an unknown outcome and answer approvals routed to the owner. Each operation is stored with the deputy's identity in the same transaction as the change and the owner is notified (`owner_notified_at` is set only when delivery worked). The deputy grant and the owner are re-checked under the workflow lock.

**Handover.** In one transaction: ownership moves, the workflow is paused, the epoch moves, pending approvals are cancelled, consents that do not allow succession lapse and deputies are removed. Root-run locks are taken after the workflow lock and before the workflow row is updated, so a concurrent claim cannot deadlock with it.
