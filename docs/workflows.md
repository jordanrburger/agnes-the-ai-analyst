# Workflows

A workflow is a process written down as data: a goal, a trigger, bindings (the
agents, people, channels and projects it uses) and steps. Agnes checks it before
it can run, stores it as an [Artifact](artifacts.md) and, in later
releases, runs it with the rights of one named person. Agents decide freely inside a step;
the shape of the process, the goal and everything the workflow may do outside
are written in the definition.

Off by default (`features.agent_workflows`, see [`feature-flags.md`](feature-flags.md)).
`features.agent_workflows_engine` runs workflows without showing them; see
[Engine only](#engine-only-agent_workflows_engine).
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
| `GET /api/workflows/dsl`, `agnes workflow dsl`, `workflow_dsl` | The JSON Schema, the action contracts and the diagram editor's field catalogue (`editor`), which also describes every edit operation (`editor.operations`, `editor.slot`); `brief` returns the schema and each action as its name, title, effect and description without `editor`, and `contract` (repeatable) returns only the named contracts in full, without the schema and `editor`, so an agent reads the index and then only the actions it uses |
| `POST /api/workflows/{id}/edits/preview`, `agnes workflow edit-preview`, `workflow_edit_preview` | Applies edit operations to a version (an Editor) and checks the result as saving would; saves nothing (see [Editing in the diagram](#editing-in-the-diagram)). `agnes workflow update --ops` previews and then saves the previewed definition against `--base-version`, only when every operation applied and the result is valid |
| `POST /api/workflows/validate`, `agnes workflow validate`, `workflow_validate` | Every problem of a definition, each with a code and a path; saves nothing |
| `POST /api/workflows/bpmn-drafts`, `agnes workflow import-bpmn`, `workflow_import_bpmn` | Converts a BPMN 2.0 file into a draft and a report of what each element became; saves nothing |
| `POST /api/workflows`, `agnes workflow create`, `workflow_create` | Saves a new workflow as an Artifact (a person or their agent) |
| `POST /api/workflows/{id}/versions`, `agnes workflow update`, `workflow_update` | Saves a new version (an Editor); a stale `base_version` is refused with `409` |
| `POST /api/workflows/{id}/versions/{k}/restore`, `agnes workflow restore`, `workflow_restore` | Saves version k's definition as a new version (an Editor), after checking it again under today's rules; a stale `base_version` is `409`, a definition that no longer passes is `422` and nothing is saved |
| `GET /api/workflows`, `agnes workflow list`, `workflow_list` | The workflows you can open; a workflow in the trash is left out for everyone, its owner and deputies included. `q` (every word of the title, any case), `active` (true or false) and `mine` narrow it (`--query`, `--active`/`--not-active`, `--mine`) |
| `GET /api/workflows/{id}`, `agnes workflow show`, `workflow_show` | Versions, pause state, one version's definition and any contract drift |

The `workflow-designer` built-in plugin (skill and a Linear-watch example in
`src/_builtin_marketplace/plugins/workflow-designer/`) teaches an agent to
interview, write, validate and save a draft; it is listed only while the switch
is on, and its trigger description carries the offer ("Shall I make this a
workflow?"). An agent never saves without the user's yes and never
activates.

### Restoring a version

"Back to version k" never rewinds history and never touches activation: it
validates version k of the same workflow under the current contracts and saves
its definition as the next version, only if `base_version` is still the head
(otherwise `409`, never retried). The new version records `restored_from`, the
version whose definition it carries with chains collapsed (restoring a restore
records the original), in the same transaction that writes it. `GET /api/workflows/{id}` returns
`undo_target` for the head, computed on the server whatever the page of
versions: `prev(v) = prev(v.restored_from)` when `v` was a restore, else `v - 1`,
and none for version 1. With v1, v2, v3 and v4 = restore of v2, the target of v4
is v1 and the target of v3 is v2, so an undo never redoes an edit that was
discarded. A trashed workflow refuses a restore.

While the switch is off, every route that writes, starts or tests a workflow
answers `404 feature_disabled`. A run can still be listed, read, cancelled and
reconciled (`app/api/workflow_runs.py`), and a workflow can still be paused,
deactivated or have a consent withdrawn (see below), because those only reduce
what runs. The CLI says workflows are not turned on, and the MCP tool list keeps
only `workflow_runs`, `workflow_run_show`, `workflow_cancel_run` and
`workflow_reconcile`.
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
| `trigger` | `manual`, or `schedule: every <N>m\|h` (at least 15 minutes, at most 366 days, counted from activation) or `cron <5 fields>` (with an optional `timezone: <IANA name>` beside `schedule`, such as `Europe/Prague`: the cron fields are read in that zone's clock, so `cron 0 7 * * 1-5` stays at 07:00 local across daylight-saving changes; a time that does not exist on the day the clocks go forward runs at the first minute after the gap (once, when that minute is also one of its times), one that happens twice runs once, at the first; the next runs the preview lists look up to four years ahead, as `next_slot` does; without `timezone` the fields are UTC, as before, and the digest of a definition without it is unchanged; `timezone` next to `every` or `after` is refused, because those count from activation or the previous run) or `after <N>m\|h` (the next run starts N after the previous live run of the workflow finished, whatever its result and whoever started it; at least 15 minutes for a person's workflow and 1 minute for a service workflow, at most 366 days; `budget.minutes` is required and at most 10080 (7 days), `time_limit_required` otherwise), or `webhook: true` (a signed call from outside starts a run once the owner arms it), or `form: {fields, by?}` (a person submits a form, see [Start from a form](#start-from-a-form)), or `event: {jira: issue_created, site: <host>.atlassian.net, project: <KEY>}` (a new issue in that Jira project starts a run once the owner arms it; see *Event start (Jira)*) |
| `bindings` | Named links to an `agent`, `person`, `role` (only with the `people` switch; a role address such as `lead:Finance / Controlling`, resolved to a person when the step runs, accepted wherever a person approves or answers a human step and refused as an email recipient), `slack_channel`, `linear_project`, `linear_issue`, `jira_project`, `email`, `phone`, `artifact`, `collection`, `web_domain` or `connection` |
| `bindings` of kind `connection` | A binding named after the provider (`linear`, `slack`) holds a connection's id or its name; the id wins, then an exact name, then a name that differs only by case when exactly one source matches. Readiness and the executor resolve it the same way |
| `consents` | Permissions other people give the workflow to use their own connection |
| `budget` | `usd`, `tokens`, `minutes` for the whole run, nested runs included; `usd` is 0.000001 to 99999999.999999 (the column's range), anything else is refused by the schema |
| `watch` | `max_failures` (1 to 20, default 3): the number of live runs failed in a row after which the workflow pauses itself; a Service Workflow ignores it (see [Service workflows](#service-workflows-errors-by-code-alerts-to-admins)) |
| `do` | An ordered list of `{name: body}` steps; names are unique and become references. The workflow's own `do` may be empty: a workflow with no steps saves (New workflow starts one), and readiness refuses it with `no_steps`. A nested list (a case, a loop, a group) still needs a step |
| step `title` | Optional on every step: 1 to 80 characters of text, shown in the diagram, the plain-language step list and the editor instead of the step's name made readable. References and per-step dedupe keys keep using the name, so renaming a step in the editor changes only its title; a definition without titles keeps its digest |
| step `agent` | A named agent works on a `task` with read-only `tools`, a typed `output_schema`, an optional `profile` and `sandbox` |
| step `call` | One outside action from the action contract registry, with `input` and an `approval` policy; `action` is accepted as an alias |
| step `retry` | On an agent step or a read-only call: `max_attempts` (1 to 3, default 1) and `backoff_seconds` (0 to 300). A failed attempt is stored as an attempt of the same step, not a new invocation; a write is never retried by the workflow |
| step `human` | A named person answers: `human: $bindings.<person>`, an optional `task`, and an `output_schema` that must be an object (default: one text field `answer`). The answer is a task row, not an approval. `human: $run.starter` asks whoever started the run; `fallback: $bindings.<person or role>` (only with it) answers a run nobody started, else the owner. `escalate: {after_hours, to, mode}` passes an unanswered question on to a second person once (see "Escalation of an unanswered question"). `person($run.starter)` is refused as an approval |
| step `workflow` | Another workflow of the same owner, pinned by `digest` |
| step `by` | Dedupe by a business-event key (`by`, `scope: workflow`) |
| control `switch`, `fork`, `for`, `do` | Cases with `when` and a `default`; 2 to 8 fixed branches joined when all finish; a loop with a required `max_iterations` (at most 20) |
| control `rework` | A block that starts again from its first step when an approval inside it is rejected: `rework: {max_repeats: 1-5, do: [steps]}`. See [Rework loops](#rework-loops) |

Expressions (`when`, `while`, `dedupe_by`) are bounded: references
(`$bindings.x`, `$run.previous_success`, `$step.output.field`), literals,
`== != < <= > >=`, `and or not` and parentheses nested at most 32 deep; nothing
else. A reference must name a binding, a run variable or a step that runs before
it; a step's own `checks` may also use that step's output (`$ask.output.count > 0`).
A reference into an output whose fields are declared (an `output_schema`, or a
loop item of one) must name one of those fields, or it is refused with
`unknown_output_field`. A step's `checks` may also be plain sentences; one written
as an expression follows the same rules and is refused at save when it nests deeper.

Rules the validator enforces beyond the schema:

- Every `call` uses a registered contract; unknown actions are refused.
- Every destination field of the contract (a channel, an issue, an artifact, a
  project) is a fixed value or a `$bindings.<name>` of the right kind. A value
  taken from a step's output, the run or an embedded reference is refused: agent
  output may fill content, never a destination.
- A write needs an explicit `approval`: `none`, `person`,
  `agent($bindings.x)`, `person($bindings.x)` or one agent plus one person. A
  stage may also read `agent($bindings.x) or person($bindings.y)`. An agent
  stage always names the agent that decides: a bare `agent` or `agent or person`
  is refused (`invalid_approval`). When a stage is denied, the step's and the
  run's error carry the reason ("approval denied for step mail: …"); a nested
  run hands its parent only "approval denied for step mail", because the reason
  can quote the nested workflow's action and the parent's readers may not see it.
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

## Templates

A curated gallery of workflow templates (PRD slice W91, decision D23): starting points a person picks and the
designer agent adapts to the case, never workflows that run as shipped. Each template is one file in the
`workflow-designer` skill, `templates/<id>.yaml`, with a `template` block (`title`, `department`, `summary`) and a
`definition` in the workflow language. Its bindings are placeholders (`your-...`, `example.com`) and its queries name
placeholder tables, so a template saved unchanged fails readiness until those are replaced. The id is the file name
(lower case letters, digits and dashes). Departments come in a fixed order (`DEPARTMENTS` in
`src/workflows/templates.py`); a template in another department sorts last.

The templates ship in the image with the skill, the same on every instance, and are generic: no customer names,
tables or addresses. The set is 10 to 15 templates. `src/workflows/templates.py` reads them once per process.
`GET /api/workflows/templates` lists them with the actions each uses (by contract title), `missing` (what it uses
that is off on this instance: data reads, email, Jira, web pages, a phone call, or rework loops) and `available`
(true when nothing is missing). `GET /api/workflows/templates/{id}`
returns one with its `definition` and its YAML. Both need what `/api/workflows/dsl` needs. CLI
`agnes workflow templates` and `agnes workflow template <id>`, MCP `workflow_templates` and
`workflow_template_get`.

`/workflows` has **New workflow**: a dialog with one box, "What should happen, and when?", three example templates as
chips and an **All N templates** step that lists the templates by department, with a search. A chosen template shows
what it does, when it starts, its steps and the services it uses, and what is not available on this instance.
**Start** creates the workflow at once as an empty draft (`POST /api/workflows` with `workflow`, `goal`, `trigger:
manual` and `do: []`; the title is the description's first line, at most 80 characters, or the template's title; a
description longer than 500 characters goes to `description`), then opens it on the Diagram tab with the designer
bubble open. The description, or "Start from the "X" template (workflow template id) and adapt it to my case." plus
anything typed, is handed to the page in memory (never the URL or storage) and sent as the designer's first message
with the working copy, so the designer proposes the steps with `workflow_edit_preview` and the person saves the first
real version. The working copy always starts empty, so a template whose actions are off here never fails at Start; the
designer reads the template with `workflow_template_get`. YAML stays in the editor (**Show as YAML**, **Edit as
YAML**). The design note is `docs/superpowers/specs/2026-11-22-new-workflow-in-diagram-design.md`.

Adding a template: add the file, keep it valid with every workflow feature on, and keep the count within 10 to
15. `tests/test_workflows_validator.py` validates every template with all features on and checks its department,
id and the count.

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
| `slack.read_messages` | read | safe | `channel` |
| `linear.create_comment` | write | once | `issue` |
| `slack.post_message` | write | once | `channel` |
| `jira.create_issue` | write | once | `project`, a `jira_project` binding only |
| `phone.call` (needs `voice_calls`) | write | once | `to`, a `phone` binding only; asynchronous: the step finishes when the call's result is published |
| `app.run_job` (switch `data_app_jobs`; service workflows only) | write | once | none: `app` and `job` name the one granted job; asynchronous: the step finishes when the job run ends |
| `artifact.update` | write | keyed | `artifact` |
| `agent.start` | write | once | `agent`; written as an `agent` step |
| `agnes.query` | read | safe | none: the tables it reads are pinned at activation |
| `agnes.search_collection` | read | safe | `collection`, a `collection` binding |
| `web.fetch` | read | safe | `domains[]`, `web_domain` bindings |
| `tool.read` | read | safe | `connection`, a `connection` binding; the `tool` is pinned at activation, see *Connected tools* |
| `tool.write` | write | once | `connection`, a `connection` binding; needs an approval other than `none` |

Retry classes: `safe` reads may be retried; `keyed` writes carry a key the
service honours; `once` writes get at most one attempt, and a lost reply is an
unknown outcome that a person or a reconciliation settles. An attempt the executor
knows was not sent (`not_sent`) does not count: see *Not sent* under [The engine](#the-engine).

### Action presets

A named action over one tool of a connection is a preset: one reviewed YAML file in
`src/workflows/presets/`, named after the action (`slack.read_messages.yaml`), from which the registry
generates the `ActionContract`. The editor catalogue, readiness, pins, the validator, disclosure and an agent
step's tool claim work on that contract and do not know it came from a preset. One executor runs every preset
(`PresetRead` in `src/workflows/actions/connected.py`, on the shared `_Base`): it plans, authorizes and
rechecks like the other connected actions, maps the inputs to the tool's arguments, adds the fixed arguments,
refuses a forbidden one, calls the tool with `call_connected_tool`, maps the reply and checks the result
against the output schema. Today `linear.read_issues` and `slack.read_messages` are presets; the other Linear,
Slack and Jira actions move one pull request at a time, each keeping its fingerprint. Presets live in the
repository and change through review, because a preset decides which data counts as which source, where it may
flow and how a reply is read; an admin cannot define one.

```yaml
name: slack.read_messages
title: Read Slack messages
description: Reads the latest messages of a Slack channel, or only those posted since a time, as one text.
service: slack
provider: slack
tool: slack_read_channel
effect: read
retry: safe
inputs:
  channel: {destination: slack_channel, argument: channel_id, label: Channel, help: "The Slack channel to read."}
  since: {required: false, argument: oldest, format: unix_seconds}
fixed_arguments: {limit: 100, response_format: detailed}
output:
  text: messages
  pagination?: pagination_info
source: slack_channel
flows_to: [slack_channel, email, linear_issue, jira_project, artifact, phone]
```

- **Identity.** `name` matches the file name; `title` and `description` are what the editor shows, and
  `service` is the editor group (a key of `_SERVICES` in `contracts.py`). `provider` names the connection
  binding the call uses (`$bindings.<provider>`, of kind `connection`), and `tool` is the tool's `original_name`
  in that connection's tool registry. Check the real tool name and its reply in the registry or by calling it
  before writing a preset; do not guess either.
- **Effect.** Only `effect: read` with `retry: safe` is supported. Write presets come with the move of the first
  write action, which needs its success envelope (a message id, a comment id) in the mapping.
- **Inputs.** Each input names the tool `argument` it fills. `type` is `string` (the default), `integer` or
  `string_list`; `required: false` makes it optional. `destination: <binding kind>` makes it a destination: a
  required text value that is fixed in the workflow or taken from a binding, never from a step's output, and that
  the agent tool claim fixes to the same argument; `allow_literal: false` accepts only a binding. `format:
  unix_seconds` sends a time, such as `$run.previous_success`, as Unix seconds (a value that already is a number of
  seconds passes unchanged; anything else is refused at planning). `label` and `help` are optional when the input
  name has a shared text (`since`), otherwise required.
- **Arguments.** `fixed_arguments` are added to every call a `call` step makes. `forbidden_arguments` are refused:
  the loader refuses a preset that sets one, and the agent tool claim refuses an agent's call that passes one. Each
  argument is set by one input or one fixed argument. An agent step that lists the action in `tools:` calls the
  tool itself: the claim fixes only the destination arguments and refuses the forbidden ones, so fixed arguments
  and input formats do not apply there, and the agent passes the tool's own arguments (Slack's `oldest` in Unix
  seconds).
- **Output.** Each output field reads the reply with a dotted path (`state.name`; `$` is the whole reply or
  item). A list of paths is read in order and the first that holds a value of the field's type wins; that is how
  a field is renamed and how one reply shape or another is accepted. A value of the field's type is text (a number
  is written as text, empty text counts as missing), an integer, a number or true or false (`type` in the long
  form `{from: <paths>, type: integer, default: 0}`). `default` is used when no path holds a value. A field whose
  name ends in `?` is optional and left out when missing; a missing required field refuses the reply. At most one
  field is a list: `{each: <paths to the list>, fields: {...}}`, whose fields are read from each item; an item
  without one of its required fields is skipped, and a list with items none of which can be read refuses the
  reply. A reply object with a non-empty `error` or `errors` is refused, naming the error only when it is a short
  code. Nothing else is possible: no expressions, no code, no calls to other tools, nothing read but the reply.
  The output schema is generated from these fields, so it cannot drift from the mapping.
- **Data flow.** `source` is the source kind a read adds to the disclosure rules and `flows_to` the destination
  kinds its data may reach, each pair acknowledged by the owner at activation (a `phone` pair only while
  `voice_calls` is on). The pairs of all presets and the fixed pairs in `validator.py` add up: `linear_project`
  keeps its fixed pairs until `linear.read_comments`, which shares the kind, is a preset too. `provider` may not be
  `agnes` or `connection`. A read with a non-Agnes provider is outside content, so every outside write in the same
  workflow needs a person's approval; give the kind its words in `OUTSIDE_SOURCES` (`validator.py`) and
  `_SOURCE_WORDS` (`readiness.py`).
- **Pins.** Moving an action to a preset must keep its fingerprint, or list the old one in `earlier_fingerprints`
  so active workflows pinned to it keep running. Add the action and its pre-move fingerprint to
  `FINGERPRINTS_BEFORE_THE_MOVE` in `tests/test_workflows_presets.py`.
- **Adding one.** Write the file, run `tests/test_workflows_presets.py` (every file is loaded and checked at import,
  so a broken preset stops the app from starting), add the action to the table above and to the user guide, and
  add a changelog fragment. No switch: a preset runs under `agent_workflows` like every connected action.

`slack.read_messages` returns `text`, the channel's messages as Slack's `slack_read_channel` formats them (newest
first, at most 100, each with its author, time, message TS and thread and file notes), and `pagination`, Slack's
note on whether more are available. The Slack tool returns the messages as one formatted text, not as a list, so
the output is that text: pass it to an agent step, or quote it in a message. `since` becomes Slack's `oldest`,
because the tool reads only Unix seconds there and returns nothing for an ISO time. `channel` is what the Slack tool
takes as `channel_id`: a channel's name or ID, or a person's user ID, which reads the direct messages between the
connection's account and that person.

### Connected tools (`tool.read`, `tool.write`)

PRD slice W90, decisions D22 and D38. The author picks the tool a step needs from a connection, and the workflow
calls it; the closed registry above stays for the named contracts, and these two are generic.

```yaml
- accounts:
    call: tool.read
    input: {connection: $bindings.crm, tool: list_accounts, arguments: {limit: 50}}
    output_schema: {accounts: [{email: string, last_login: string}]}
- ticket:
    call: tool.write
    input: {connection: $bindings.crm, tool: create_ticket, arguments: {title: "Review", body: "$accounts.output.accounts"}}
    approval: person($bindings.it_lead)
```

- **The tool.** `tool` is a literal name of one tool of the bound connection; `arguments` is an object that may hold
  references. The author declares the class: `tool.read` or `tool.write`.
- **Read or write.** A tool is a read only when an admin marked it read-only in the connection's tool registry:
  `PUT /api/admin/mcp-tools/{id}` with `mutating: false` or `admin_read_only: true`
  (`agnes admin mcp tool update <tool_id> --no-mutating` or `--read-only`, or **Mark read-only** in the tool's ⋯ menu in
  the source's **Registered tools for this source** in the admin UI) records `tool_registry.admin_read_only`,
  and the tool must still be `mutating` false. `admin_read_only: false` (`--no-read-only`) takes the mark back and
  leaves the tool non-mutating; a workflow activated while the tool was marked then stops with `tool_changed` until the tool is marked again. `readOnlyHint` from the
  server is not trusted, and neither is the `mutating` false that registration copies from it. `tool.read` on any
  other tool is red in readiness (`tool_not_readable`, naming the command) and refused at run time; such a tool is a
  change: `tool.write`, an approval, simulated in a test run and a disclosure destination. A read also needs the tool
  to be an enabled passthrough tool granted to the credential subject, and `tool.write` needs the subject's mutating
  grant on the tool, as every connected write does. The subject is the one the authority gate picks (`_permitted`):
  the owner, or, when a consent lends the binding for `tool.read` or `tool.write`, the lender. A lent binding that no
  named lender covers for the operation gets no grant check, because the consent checks are already red.
- **Pinned at activation.** Readiness pins each step's tool (`pins.tools`: the connection, the tool, a digest of its
  input schema and whether it changes things). When the registry changes either, a run of the active activation
  blocks before calling the tool (`tool_changed`) until the owner activates again. The change belongs to the active
  activation, not to the version being checked: readiness reports it as `tool_changed_since_activation`, an `ok` check
  whose fix opens the activation of the checked version, and `readiness_state` is `ready_to_activate` instead of
  `active_ok` while the active pins differ from the current ones. Activating validates the current rights and pins
  the tool as it is now, so the old pin never blocks it.
- **Input.** The rendered arguments are checked against the tool's input schema from the registry (64 KB at most);
  a mismatch fails the attempt before anything is sent. The upstream wrote that schema, so it is evaluated by
  `src.schema_evaluation` in a child process held to a few seconds of CPU time and a memory cap, never in the
  engine: a schema that cannot be evaluated in that bound fails the attempt (`tool_schema_unevaluable`), one that is
  not valid JSON Schema is not checked, and an evaluator that cannot run blocks the run until it can
  (`schema_check_unavailable`).
- **Approvals.** `tool.write` needs `approval` other than `none`. The approval card shows the connection, the tool and
  the exact arguments, and where each value comes from.
- **Receipts and retries.** A read is retried safely. A write is sent once: the receipt is the reply's digest, an
  error reply is rejected, and a timeout or dropped connection after sending is an unknown outcome that a person
  settles ("carry on, it was sent" or "mark as not sent"); it is never retried by itself.
- **Output.** Without `output_schema` the output is `{data, text}`, the tool's structured reply and its text (20,000
  characters at most); pass it whole to an agent or a loop. With `output_schema` (shorthand, as for an agent step)
  the output is the reply's structured data, checked against it at run time; a mismatch fails a read.
- **Disclosure.** `connection` is both a source kind (data a `tool.read` returns) and a destination kind (what a
  `tool.write` sends); every existing source may pair with it and it may pair with every destination, acknowledged by
  the owner at activation.
- **Authority.** For these two contracts the provider is the name of the `connection` binding, so connection pins,
  consents and the mutating-grant check apply per step; the dispatch-time checks resolve the same step.
- **Dedupe.** `dedupe_by` works on `tool.write` like on any write.
- **In an agent step.** `tools:` may also list `$bindings.<connection>.<tool>`: the step's agent may then call that
  tool of the connection itself, with arguments it chooses. What changes in the step session's tool limits: the claim
  (`StepClaim.tool_ids`) admits, next to the named read contracts' tools, the registry id of each such tool, with no
  fixed-argument rule. It is admitted only when it is an enabled passthrough tool on the connection pinned for that
  binding, an admin marked it read-only (as for `tool.read`; the upstream's `readOnlyHint` is not required and not
  trusted), the connection signs in as each person, and its pin (`pins.tools["<step>/<binding>.<tool>"]`) still
  matches; anything else blocks the step before it starts. The session still uses only the tools that are both in
  the claim and in the agent's own tool policy, and an agent step never writes. An agent step never uses a lent
  connection's credential: it authorizes `agent.start`, a contract with the owner's service credential, so its
  session runs as the workflow owner and every tool call checks the owner's sign-in and tool grant
  (`enforce_action_sign_in`), as it does for the named read contracts in `tools:`. A consent that lends the binding covers only call steps on it. Readiness checks and pins these tools like `tool.read` (`tool_unavailable`,
  `tool_not_readable`, `tool_changed_since_activation`) against the owner, and when the binding is lent it also checks
  the owner's own access to the connection; the step's provenance and the disclosure pairs carry the source kind
  `connection`.
- **In the diagram editor.** The editor lists a connection's tools from `GET /api/workflows/connection-tools?connection=<id or name>`
  (the same authoring gate as `GET /api/workflows/dsl`; web editor only, no CLI or MCP twin, because an agent reads the
  tools through the connection's passthrough tools and writes the definition in YAML). It answers
  `{source: {id, name, personal_login, connected}, tools: [{name, description, input_schema, read_only, mutating,
  may_call}]}`. It lists only the tools the caller may use, the same set the caller's passthrough listing holds (an
  admin sees every enabled one; anyone else sees the tools granted to their groups on sources visible to them), and a
  restricted principal such as an agent credential gets `403 principal_not_supported`. The connection is matched by
  id, then name, then a unique case-folded name, among those visible sources only; anything else is
  `404 connection_not_found`, so an unknown, turned-off and hidden connection look the same. `name` is the original
  name a step's `tool` input uses, `read_only` is the admin mark above, `mutating` is the registry's flag, and
  `may_call` says whether the caller may call it, a mutating tool needing the grant to change things. These are hints
  for the editor: readiness stays the authority for the workflow's owner and for a lent connection. The Action select then offers one group, **Tools of <binding>**, per `connection` binding, next to the
  named actions, and so does the **+** menu's **Find an action**. Picking a tool writes `call: tool.read` for a
  tool marked read-only and `call: tool.write` for any other, with `input.connection: $bindings.<binding>` and
  `input.tool`, and drops the step's `arguments`, which belonged to the old tool. A step already on `tool.read` or
  `tool.write` gets a **Tool** select instead of a text field, which switches the step between the two the same way,
  and **Arguments** drawn from the tool's input schema as the params of an app's job are: a text or number
  argument takes a value from an earlier step, and an argument the schema does not list stays as written, shown
  read-only. An approval is never chosen for the author: a `tool.write` step still shows its approval field and
  its problem until one is set. In an agent step's **What the agent may use**, the choices are grouped by system (Linear, Slack and a
  **Tools of <binding>** group per connection binding) with the names and icons of the Action menu, and each read-only
  tool of a connection that signs in as each person is a switch that writes `$bindings.<binding>.<tool>`. For the
  owner, a system the workflow cannot use is greyed out with its reason and a fix (**Add a binding…**, or **Open
  Connections**; the dialog's Connection is a picker of the connections the person can use, preselecting the one named
  after the system, and a text field only when the list cannot load): no binding named after the provider and no connection of that name the owner can see, or a binding
  whose connection is not visible. Its tools cannot be turned on, and one that is already on is marked at the field
  and blocks **Save as a new version**, mirroring the readiness check of an agent's reads. When the editor cannot see a
  connection, the **Tool** field stays a text field.

### Data for agents

Agnes's own data reaches a workflow in two ways. An agent step may name the tables and collections it reads itself
(`data`, below), and two read contracts read data in a `call` step whose result becomes a later step's `input`.
Naming either contract in an agent step's `tools` is refused at save (`tool_not_agent_readable`).

**An agent step's own data.** `data.tables` lists registered table ids (at most 20, a file uploaded to the Library
is a table whose id starts with `collection_`) and `data.collections` lists `collection` bindings (at most 5):

```yaml
- find_part:
    agent: $bindings.support
    task: "Find the part the customer asks about: $run.input.question"
    data:
      tables: [parts, collection_col_ab12_stock_cd34]
      collections: [$bindings.manuals]
    budget: {usd: 0.5, queries: 20, rows: 5000}
    output_schema: {part: string, in_stock: boolean}
```

While the step runs, its agent gets three read-only tools in its own `agnes mcp`: `query_tables` (one SELECT a call),
`search_collection` and `read_collection_file`. Each call goes to `POST /api/workflow-steps/data/{query,search,read}`
through the step's broker ticket (the only other paths an action-mode session reaches are the passthrough ones), and
is answered only for that step's own session while its claim is live. A query runs as the workflow's owner through
the same code as `agnes.query` (`run_catalog_query`, catalog access, access policies, the BigQuery and Databricks caps),
and before it runs its tables resolve on the same catalog snapshot: a table the step does not name refuses the query
(`table_not_named`) and a table whose identity changed since activation refuses it (`tables_changed`); the agent sees
the reason and may try again. A result is at most 1,000 rows and 256 KB. A search or a read runs as the owner over a
collection the step names, by its id or binding name (`collection_not_named` otherwise). Limits per step:
`budget.queries` (default 20) counts queries, searches and reads, refused ones too, and `budget.rows` (default 5,000)
counts rows, passages and pages; they are part of the step's budget, and once one is used up every further call
answers `query_limit_reached` or `row_limit_reached`. Every call is kept in the step's agent run
(`outcome_json._agnes_data_reads`, which closing the run keeps and an agent's own answer cannot set) with its SQL or
search text, sources, row count and outcome, and the run page shows it (`steps[].data_reads`, `steps[].data_limits`).
When the agent finishes and none of its reads found anything (no read that succeeded with rows, passages or a page,
including no read at all when the step lists no `tools` of its own), the attempt fails with `step_data_empty` and is not retried: the error names the step and
counts its searches, queries and file reads, and the run ends failed before any later step writes. The decision
carries the counts (`data_reads`), and the run lists "An agent step found nothing in its data."
Readiness pins the tables per step by identity, the same way as an `agnes.query` step, and reports a table that is not
registered (`data_table_missing`) or that the owner cannot read (`data_table_access`) at `do.<step>.data.tables`; each
collection binding is pinned and checked as below. A collection binding whose files (up to 200; a larger collection is not checked) are
all files Agnes turns into tables (`TABULAR_EXTS`: CSV, TSV, XLSX, Parquet, JSON) is red with
`collection_files_are_tables` at `bindings.<name>`, naming the derived tables to list under `data.tables`, since a
search finds no passages in it. A service workflow cannot name data on an agent step yet
(`agent_data_service`): it runs as Agnes, and reading data as Agnes needs its own rule.

**`agnes.query`.** The input is one `sql` string written in the definition. It takes no value from a step, a binding or
the run, and is checked at save by the same SELECT-only gate `POST /api/query` applies (one statement, no DML, no
file or catalog sources, at most 20,000 characters). At execution it runs as the workflow's owner through the same
code as `POST /api/query` (`run_catalog_query`), so catalog access, access policies and the BigQuery and Databricks
caps apply to the owner exactly as they would to the owner typing it. The answer holds `columns`, `rows`
(arrays), `row_count`, `truncated` and `sources`, at most 1000 rows and 2 MB; a cut sets `truncated`. Values become
plain JSON: decimals and times become text, binary becomes hex, `NaN` becomes `null`.

**Tables are pinned by identity.** Readiness resolves every table the query reads to its registry id and the time it was
registered, and checks that the owner can read it; activation pins that list per step. A table dropped and registered
again under the same id, or a name that now means another table, is a different identity. Before the query runs, the
tables resolve again on the same catalog snapshot the query then runs on, and any difference refuses the step
(`tables_changed`) until the workflow is activated again. Retry class `safe`; a test run runs it live.

**BigQuery SQL.** A query the local engine cannot parse (a backtick BigQuery path) is accepted only when every table
reference is a full dataset path (`` `project.dataset.table` `` or `` `dataset.table` ``) that resolves to a registered
table; each resolved table is pinned. A bare table name, any CTE (`WITH`), and a correlated array join without
`UNNEST` are refused with "For BigQuery tables in a workflow, write full dataset paths; use UNNEST for arrays; CTEs
are not supported".

**`agnes.search_collection`.** `collection` is a `collection` binding (never a literal and never taken from a step);
`query` is text and may come from an earlier step's output; `top_k` is 1 to 20 (default 5). The search runs as the
owner over that one collection: a collection the owner cannot read answers nothing, and a tiered collection whose text
the owner may not see returns no passages. Readiness pins the binding's collection id and checks the owner can read it.
The answer holds `results` (`text`, `filename`, `score`, `source_url`) and `sources`.

**Disclosure.** Each table is a source `agnes_table:<id>` and each collection a source `collection:<id>`, whether
an `agnes.query` or `agnes.search_collection` step reads it or an agent step names it in `data`. Like any
read source, each pair of source and destination the workflow can reach (a Slack channel, a Linear issue, an
artifact) needs the owner's acknowledgement at activation. A query whose tables cannot be identified at that moment
is an unknown source and blocks the destination. Data read from tables or a collection may also reach an email recipient or a Jira project, and a phone call where `voice_calls` is on; a reply read with `email.find_replies` may reach a Slack channel, a Jira project or an artifact. These pairs need the owner's acknowledgement like the others, and the sender's consent digest covers every source that can reach an email.

### Web pages for agents

The `web.fetch` read contract lets a workflow read public web pages and hand their
text to an agent step as input, the same way data reads do. There is no web search: a workflow names the pages itself.
Naming `web.fetch` in an agent step's `tools` is refused at save. It uses `credential_source: owner_service` only so
that the owner's activation and authority are checked like any other read; it sends no credentials of any kind.

**Domains.** A `web_domain` binding is one exact lowercase ASCII (punycode) host such as `example.com`. There are no
wildcards: an author lists each host (`example.com` and `www.example.com`), and a value with `*`, a port, a path, a
trailing dot, an IP address or a non-ASCII name is refused at save. The step's `domains` input lists the bindings it
may use (`$bindings.x`, never a literal), so one fetch does not inherit every domain of the workflow. Readiness pins each
step's domain list in `pins["web_domains"]` and the executor compares it again before every send
(`web_domains_changed`). The policy (exact host matching, limits) carries a revision that is part of the
contract fingerprint, so a release that changes it shows as contract drift until the workflow is activated again.

**Urls.** `urls` holds one to five entries. Each is either an `https` URL written in the definition (its host must match
a domain of the step) or exactly `$<step>.output.results[N].links[M].url` of an earlier `web.fetch` step. Nothing else
can build a URL: not a query result, a mail, the run input or an agent's text, because the address itself would carry
the data out before any approval. At execution a link reference must be a link that step actually returned in this run
(`url_not_from_fetch`), checked against its stored output.

**URL policy,** applied to every input URL and to every redirect hop before the request is sent: `https` only, port 443
only, no user name or password, no IP literal, no control characters, spaces or backslashes, at most 2048 characters, the
fragment dropped, and the host lowercased (IDNA to A-labels) and matched against the step's domains. Addresses are also
required to be globally reachable, which excludes private, loopback, link-local and shared (`100.64.0.0/10`) ranges.

**Request.** One fresh client per URL, redirects followed by hand (at most five) from the logical URL so the pinned IP never
appears in the answer, no cookies, no authorization, no referer, fixed `User-Agent: Agnes-Workflow/1 (+web.fetch)`,
`Accept-Encoding: identity` (a compressed answer is refused), no read waits more than 2 seconds for a chunk, a charset other than UTF-8, ASCII, ISO-8859-1..15 or Windows-1250..1258 is read as UTF-8, only `text/html`, `text/plain` and `application/json`.
Each URL has 10 seconds in total across the lookup, connecting, the TLS handshake, the response headers (including any `100 Continue`), redirects and body: the exchange runs in a worker, and every socket operation checks the absolute deadline and a cancel flag, so nothing is sent or read after it, the body is cut at 2 MiB while streaming, and a
call has 60 seconds. A run reads at most 50 pages across loops, retries and nested runs (`fetch_budget_exhausted`).

**Answer.** `results` has exactly one entry per input URL, in the same order (a repeated URL is read again and counts again toward the run budget): `url`, `final_url` (the logical address after redirects), `status`
(`ok` or `error` with an `error_code`), `title`, `text` (scripts, styles and embeds removed, `<base>` ignored, at most
20,000 characters; only the first 256 KB of HTML is parsed and a cut sets `truncated`), `links` (`text`, `url`; the same final host and inside the step's domains, at most 50), `truncated`,
`fetched_at` and `content_digest`; `sources` is `web:<domain>` for each pinned domain, never read from the page. The whole
answer is kept under 120 KB. A page that fails is reported in its own entry and never dropped. When every page fails the
step fails: a refusal by the policy, a 3xx answer that is not followed, a 4xx answer or a body that is too large is permanent and is not retried, a network
error, a timeout or a 5xx answer is transient and follows the step's `retry`.

**Snapshot and retries.** The successful step output is the snapshot: a resumed run replays it and a new run fetches fresh
pages. `retry: safe` means a fetch may be repeated, so a crash after the pages were read but before the output was saved
reads them again. A test run fetches the live pages (only writes are simulated); a step seeded from an earlier run keeps
its original content and timestamps.

**Disclosure.** `web` is a source kind (`web:<domain>` from the pinned domains). Web pages may reach an artifact, an
email or a Slack channel, with the owner's acknowledgement like any other source; they may not reach a Linear issue
or a Jira project. Because page text can try to steer an agent, a workflow that contains a
`web.fetch` (or a nested workflow that does) must give every outside write an unconditional `person` approval: `agent` and
`agent ... or person ...` do not count, including inside nested workflows, switches, forks and loops
(`web_write_needs_person`). `agent.start` is not an outside write. The same rule covers every other read of content
someone outside the organization can write (`outside_write_needs_person` when no web page is read). It covers:
- every read contract of a system outside Agnes (`linear.read_issues`, `linear.read_comments`, `tool.read`, and any
  later one whose provider is not `agnes`), and an agent step listing such a tool or `$bindings.<connection>.<tool>`;
- `email.find_replies`;
- `phone.call`, whose result carries what the callee said;
- a `webhook` or Jira `event` trigger when the definition reads `$run.input`;
- a nested workflow that does any of these.

The rule is decided in `src/workflows/validator.py` (`outside_source`, `check_web_writes`). Reads of the instance's
own data (`agnes.query`, `agnes.recipients`, `agnes.search_collection`) and a person's own form input do not trigger
it.

## Contracts of the data model

The tables exist in the Alembic revision `0403_agent_workflows` (plus `0404_workflows_updated_at_index`, the recency index the list pages by, and `0405_workflow_watcher`, the watcher's queue and failure counter); the engine,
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
   `CHECK`). A workflow with a schedule (`every`, `cron` or `after`) runs one live
   root run at a time: creating a live root run while another one is open is
   refused (`run_already_open`, `409` for a manual start; the sweep skips the
   slot), checked under the workflow lock in `insert_root_run_in`; test runs
   and replays are not counted. An `outcome_unknown` run stays open (the sweep does not
   wake it and its time limit does not end it) until the action is reconciled, so it
   holds the schedule too, as it did before for scheduled runs. An `after` slot is the newest live root run's
   end plus the delay (the activation time before any run), recomputed under
   the same lock. A schedule slot is deduplicated by `(activation, trigger_kind,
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
   reconciliation (`reconciled_accepted` or `reconciled_not_sent`). A person asks for it
   through `POST /api/workflow-runs/{run}/invocations/{invocation}/reconcile`: the workflow's owner, an active
   deputy (re-checked in the reconcile transaction) or, for a write made with a lent connection, the lender. Under the
   root-run lock the unknown receipt moves once; the same answer again reports `already_decided`, the opposite one is
   refused, and the run is woken. A lender whose consent was revoked later may still settle their own unknown send: it
   left from their account, and revoking stops only future sends.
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
    pairs a definition connects. The supported pairs are the ones
    `supported_disclosure_pairs()` (`src/workflows/validator.py`) returns, among them a
    Linear project to a Slack channel, an email or an artifact, and a web page to an
    artifact, an email or a Slack channel; each needs the owner's acknowledgement
    recorded at activation, and any other pair is reported as blocked.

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

A run is one root run (plus nested runs sharing its root) driven by the durable job queue: the job kind `workflow-run` holds the run's coordinator, `workflow-sweep` (every minute, from the scheduler) starts due schedule slots, expires approvals and queues a job for every open run that has none. Neither uses the legacy scheduler path. A coordinator pass (a tick) walks the saved definition from the top; every finished step is read back from its saved row, every control decision (the chosen switch case, a loop's list, a while check) is saved before its successors are scheduled, so a restarted pass repeats nothing.

| Part | Rule |
|---|---|
| Fence | Every write of a tick (steps, run states, invocation planning, child runs, claims, send marks, receipts, event observation, budget reservations and approval cancellation) checks, in the same transaction, after the root-run lock and against the wall clock, that its job's lease is still held. A worker whose lease expired gets `lease_lost` and stops. |
| Orphans | At the start of a tick, an attempt left `claimed` by a lost worker is closed as rejected (nothing was sent); one left `sent` is closed as unknown for a write (never retried, reconcile it) and as rejected for a read. The same happens whenever a run fails, before its open steps are stopped, so a failed run never keeps a write in flight: an error between the send and its receipt (for example an answer Postgres refuses) leaves an unknown outcome a person can settle, not an attempt nobody can close. |
| Effects | A `call` step goes plan, claim, mark sent, send, receipt through the dispatch API. The claim re-checks cancel, pause, epoch and approvals; the receipt and the step's result are written in one transaction. A send that raises is unknown for a write and rejected for a read. A keyed write may resend after a definite refusal with the same key and never consumes its approval again. |
| Not sent | An executor answers `not_sent` when it knows nothing left the instance and the cause can pass: the mail relay could not be reached or answered a 4xx before the message body, or the connector of a connected tool, Linear, Slack or Jira was busy. The attempt is recorded with state `not_sent` (its receipt is `rejected`) and does not count against the step's or the invocation's attempts, so a `once` write keeps its single real attempt. The step tries again after 1, 5 and 15 minutes (`NOT_SENT_BACKOFF_SECONDS`) and reuses its approval; the claim refuses more than three `not_sent` attempts (`NOT_SENT_RETRIES`). After the third retry the step fails with code `not_sent` and "tried 4 times". A run that fails this way is left out of the watcher's failure count, so a relay restart never pauses a workflow; a Service Workflow treats `not_sent` as transient. |
| Stored outputs | A step output, a write's answer and a planned payload must be JSON text without a NUL character (Postgres refuses `\u0000`) and at most 1 MiB (`MAX_STORED_BYTES`); an agent or read answer past that is an invalid output, a write's answer is dropped and the write still counts as sent. A connected tool (`tool.read`, `tool.write`) is called with a 512 KiB reply cap (`MAX_REPLY_BYTES`); the named Linear, Slack and Jira actions keep their own bounded outputs: a larger answer is refused for a read and kept without its data for a write (`too_large: true`). NUL characters are removed from connected-tool replies before anything reads them. |
| Authority | The executor builds the authority operation (it knows the contract) and answers `authorize(plan, ctx)`; the engine asks right before planning and again before every claim, and before an agent starts. A missing, empty or failing answer blocks the step as `authority_unavailable`; a denial or `ActionBlocked` blocks it with the reason. The credential subject and consent are stored on the invocation. |
| Retry | `retry` on an agent step or a read call: a failed attempt is an attempt of the same step, with `backoff_seconds` between attempts. Executors must treat `run` and `send` as idempotent for one invocation key and attempt. |
| Deadlines | A step `budget.minutes` and the run's `budget.minutes` are durable: they are checked on every tick, so a restart does not extend them. A number of minutes too large to be a date sets no deadline. A step's time keeps counting while the step is blocked: an agent step the authority check or the executor blocks is stored as `blocked` with the reason (`decision.blocked`), and when its `budget.minutes` runs out first it fails with code `blocked_too_long` and that reason, not with the plain time-budget error. |
| Errors | A tick that raises an error the engine does not expect fails the run with `the engine could not process this run: <error>` and writes the traceback to the server log, so the watcher counts the run and a schedule goes on to its next slot. A lost lease, a pending cancel and a database or network error are left to the next tick. |
| Lost ticks | Each tick marks the root run (`tick_started_at`) when it starts and clears the mark when it ends; a tick that ends normally also resets `lost_ticks`. A tick whose process died (or whose lease expired mid-tick) leaves the mark, and the next tick counts it. After three lost ticks in a row (`LOST_TICK_LIMIT`) the next tick fails the run with code `ticks_lost` instead of walking it again, so a run that kills its worker is not queued again forever. An error the tick raises and the engine retries (database, network) clears the mark without counting. |
| Blocked runs | A live run's `blocked_since` is set when it first becomes blocked and kept, with the block's code (`blocked_code`), while every tick ends blocked for the same code; a block with another code starts the clock again, and a tick that ends in any other state clears it. A blocked run is checked after 1 minute, after 5 minutes once it has been blocked 10 minutes, and every 15 minutes after 2 hours, and the sweep does not wake a blocked run whose own job is still queued. Once it has been blocked for `workflows.blocked_run_max_minutes` (default 1440, that is 24 hours; 1 to 43200, read on every check) it fails with code `blocked_too_long` and the reason it was blocked, so its schedule starts again. A paused workflow and switched-off workflows are not counted (the run waits for the resume); runs waiting for an approval, a person's task or a settlement are not blocked. A nested `workflow` step whose child is no longer active at its pinned digest fails with `nested_version_moved` instead of blocking. |
| Expansion | The references of one step expand to at most 8 MB of text (`RESOLVED_LIMIT_CHARS`), counted while they are replaced; a step past that fails before anything is planned. |
| Wake | A waiting run returns a wake time to the queue, and the queue claims due jobs in order of when they became due. Events wake a run at once: a decision, a person's answer, a reconcile, a phone call that ended, a start from the API, a pause or resume, and a handover (which voids the open approvals and tasks) call `kick_run`, which clears the wait of a queued job and, when the run's job is running a tick, marks it (`run_after` set to the epoch) so the job's `defer` makes it due at once instead of at the wake the tick asked for. The sweep never wakes a run; it only queues a job for an open run that has no queued or running one (a job that was reaped or lost). A run waiting for a person (an approval or a task) is checked every `workflows.person_wait_recheck_minutes` (default 15, at most 60) as a safety net, and at the approval's or task's expiry if that is sooner; an agent step is checked every 15 seconds, other waits every minute. When workflows are switched back on, the sweep makes the runs blocked by the switch due at once. A change that wakes nothing (an activation retired, a connection or agent fixed) is noticed at the run's next check. |
| Lane | `workflow-run` runs on a lane of its own, `workflow`, spawned in every process that runs the `light` lane (`AGNES_WORKER_LANES` is unchanged), with `workflows.run_slots` slots (default 2, 1 to 16, read on every poll). `workflow-sweep` stays on `light`. |
| Switch off | A running run becomes `blocked` and sends nothing; turning the switch on resumes it. Cancel and inspect keep working. |
| Cancel | `request_cancel` marks the whole tree. The next tick asks agent executors to stop, cancels open approvals and settles reservations (released only when every executor confirmed it stopped, otherwise kept as unknown and counted), and only then finishes every run, step and planned invocation. A crash in between repeats the cleanup. A cancel that arrives while a step finishes wins: no step or run reaches `succeeded` or `failed` once a cancel is pending. A failed run stops its other open steps the same way. An attempt in flight is unknown. |
| Resume | A run in `waiting_for_approval`, `blocked` or `outcome_unknown` returns to `running` when ticked again, nested runs included. A reconcile wakes an `outcome_unknown` run (`kick_run`); the sweep only queues a job for one that has none, and only after one of its actions was reconciled. |
| Event dedup | `dedupe_by` claims the notification of every key inside the claim transaction, before the send, so two runs cannot both send; a definite refusal gives the claim back, a lost reply keeps it and the step unknown. The keys belong to the step that sent them ([Per-step dedupe keys](#per-step-dedupe-keys)). |

Step kinds: `switch` takes the first case whose `when` holds, else `default`; `default: end` or no match ends the workflow successfully. `fork` runs its branches and joins only when all succeeded; a failed branch stops further steps in the others. `for` takes exactly one of a list `in` (more items than `max_iterations` fails the loop) or a `while` check (stops at the limit). A `workflow` step runs the pinned child as a nested run of the same root and returns the child's top-level step outputs; its input is read as `$run.input`. `by` records business-event keys; `dedupe_by` on a call skips it once every key was notified, and the notification is claimed in the same transaction as the receipt. `checks` on an `agent`, `human` or `workflow` step that are expressions are evaluated; other check text is recorded as unverified. A `call` step takes no `checks`, and an empty `approval: []` is refused: only `approval: none` sends without one.

A test run reads live and never writes: a write step gets a simulated receipt (`label: simulated`, payload and destination digests) saved in the step, and no invocation. Alongside the receipt the step decision stores `planned: {payload, destination}`, the plan of the write, so run detail can show what the test would have sent; when the UTF-8 JSON of that envelope exceeds 262144 bytes it stores `planned: {too_large: true, bytes, characters, payload_hash}` instead (the hash is the receipt's). The receipt, its hashes and the dedupe state are unchanged, `planned` is stored only for test runs, it is readable by whoever can read the run's step decisions, and it lives and is retained with the run. `from_step` with `seed_run_id` seeds every step before it from the saved run's outputs (same version only); the start step is kept in the run's trigger key. Seeding is checked again on each tick (the starter must still be an Editor).

**A saved version.** `version` (REST, `agnes workflow test-run --version N`, MCP `workflow_test_run`) tests a saved version that is not the active one; naming the active version runs it on the active activation as before. It is part of workflows and needs no switch of its own (`agent_workflows`). The owner may start it for any saved version. A test reads with the owner's access, so an Editor may start it only for a version the owner saved (`workflow_versions.created_by` is the owner) or one that was ever activated (a `workflow_activations` row other than a `test` snapshot); any other version answers `403 owner_must_test` with the reason, and `GET /api/workflows/{id}` gives each version's `test_refusal` for the caller (null when they may test it), which the web, `agnes workflow show` and MCP `workflow_show` pass on. An Editor may also start a plain test run of the active version (a service workflow stays admin-only); it cannot be combined with `from_step`, `seed_run_id` or `replay_run_id`. The version's readiness is evaluated as for activation, with live probes and no acknowledgements; any non-green check other than `disclosure_unacknowledged` refuses it with `409 not_ready`. Then, under the workflow lock and in one transaction, `create_version_test_run` writes a **test snapshot**: a `workflow_activations` row in state `test` with the readiness pins and execution snapshot, `activated_by` the starter and `retired_at` null, never active and never superseded, and creates the root run on it in mode `test`. `activation_runs` (`src/workflows/locks.py`) is the one rule for which activation may drive a run: an `active` one, or a `test` one for a run in mode `test`; run creation, the coordinator's `load_info`, the ancestor gates and the step-claim query apply it, so nothing live, scheduled, webhook or form-started can use a snapshot, and an authority-epoch move fails the test run like any other. The snapshot stores the version's required data-sharing pairs in `acknowledgements` (with `shown_to` and `at`, never `acknowledged_by`), so the disclosure check in a write's plan passes and the write is simulated; the run detail returns them as `console.disclosure_not_acknowledged` with `console.version_test`. A version that uses an agent someone lent is refused until a version that uses that agent has been activated, because the lent copy is made only at activation. An idempotency key returns the same run for the same starter and version. Snapshots are left out of the activation history and a version's latest activation; like activations they keep the version and the workflow from being deleted, since their runs are evidence of what ran.

**Replay.** `replay_run_id` (REST, `agnes workflow test-run --replay RUN`, MCP `workflow_test_run`) starts a test run over an earlier root run's input and event context. It is owner-only like any test run, and the source must be a non-nested run of the same workflow that the caller may open (owner level, its initiator or an active deputy). It cannot be combined with `from_step` or `seed_run_id`. What it does:

- Runs the workflow's current active activation, whatever version the source used. Choosing an older version means activating it first; a test-only run of a non-active version is not offered. `expected_activation_id` (the web client always sends it) makes the start fail with `409 version_changed` when another activation became the active one, so a retry never silently runs another version.
- Copies `workflow_run_inputs.input` in SQL, and stores a server-built `replay_context` (`trigger_kind`, `started_at`, `previous_success`, `reconstructed`) in the same transaction, under the workflow lock and then a share lock on the source row. `$run.trigger_kind`, `$run.started_at` and `$run.previous_success` read from it; `$run.id` and the time budget stay the new run's. The context is reconstructed at replay time, not captured when the source ran: it differs from the original only when historical runs were deleted, and a source that never started is marked `reconstructed` and uses its creation time. A replay of a replay, or a seeded run of a replay, keeps the original context. A schedule source has no payload, so its replay carries the event context only. `replay_context` is never accepted from a client.
- A nested workflow run inside a replay reads `$run.started_at` from the replayed event time (its `$run.previous_success` is computed for its own workflow at that time); its `$run.trigger_kind`, `$run.id` and `$run.input` stay its own.
- Neither reads nor writes the live seen and notified state: a `by` step reports a key as unchanged only when an earlier `by` step of the same workflow in the same replay already reported it, and a read call's `dedupe_by` skip is not applied. Writes stay simulated.
- Human tasks go to the person testing with fresh due dates, nested workflows resolve their current pins, and step deadlines use execution time.
- The starter must stay an Editor while it runs (checked on each tick from the run's `replay` trigger kind, so it holds after the source is deleted). Deleting the source keeps the copy of its input.
- The idempotency key is scoped to the active activation and the source run. A replay is not a webhook delivery: no rate limit, no delivery dedupe, no concurrency cap. Each replay stores a copy of the input, so repeated replays cost storage; they are owner-only.

**Run again from the failed step.** `POST /api/workflow-runs/{id}/rerun` (`agnes workflow rerun RUN`, MCP `workflow_rerun`, the run detail's "Run again from the failed step") finishes a failed live run with a new one. `src/workflows/engine/rerun.py` holds the rules and `WorkflowRunsPgRepository.create_rerun` the transaction:

- **The run.** A new root run in mode `live` with `trigger_kind: rerun` and `rerun_of_run_id` pointing at the failed run, on the failed run's activation (refused with `version_changed` when that activation is no longer active at the current authority epoch), with a copy of its input and the definition's `budget.usd` as a fresh cap. `ck_workflow_runs_rerun_live` keeps `rerun_of_run_id` on live root reruns only, and the partial unique index `uq_workflow_runs_rerun_of` allows one rerun per run.
- **What it takes over.** The walk looks every step up by its invocation key (`step#branch#iteration`) among the failed run's own steps (`Coordinator.rerun_steps`). A leaf that succeeded there is finished `succeeded` with its saved output and `decision: {taken_over: true, from_run}`: it is not run, not approved and not sent again, and neither is a nested workflow step that succeeded. A synchronous write (`in_flight_contract` is none) whose step the failed run closed (`cancelled`) and whose invocation was settled `reconciled_accepted` is taken over, never sent again, with the output ordinary recovery gives it in an open run: the send's saved answer plus its provider reference as `ref` (`stop_open_work` keeps `receipt_id` and `unknown_output` for this), for `email.send` its recovery output (`ref`, `message_id`, `reply_address`, `recipients`, `email.send_output`) filled from the durable `send_record`, and otherwise `{}`; an asynchronous action (`phone.call`, `app.run_job`), a step that failed on its own and a send settled as not sent run again. A later step that reads a field the taken-over output lacks gets null (an empty string inside text), as in an open run after a reconcile as sent: Slack, Linear, Jira, connected tools and `artifact.update` save no answer from a send whose outcome is unknown, so `$step.output.ref` is null there. `rerun_source_steps` (`src/workflows/engine/coordinator.py`) applies the rule. The confirmation's list uses the same function. A taken-over step keeps the failed run's `send_record` next to the `taken_over` marker, so an `email.find_replies` later in the rerun reads the replies to the email the failed run sent. A switch takes the failed run's case, a `for` loop its items and a `while` loop its gates, and a rework block starts at the round it ended in, so the taken-over keys line up even when a condition reads something that moved. Everything else runs as in any live run: the failed step and every step after it, a fork branch that had not finished, a step that was skipped. `dedupe_by` and the event state are live, so a write a dedupe key already covers is skipped. Restarting "from the failed step onward" would resend a fork branch that had already finished, so the takeover is by key, not by position. A rerun of a rerun takes over from the rerun, which holds every step of the first run that succeeded.
- **`$run` variables.** `$run.started_at`, `$run.previous_success` and `$run.trigger_kind` come from the failed run, following `rerun_of_run_id` back to the first run of the chain, so a step that reads them computes what the failed run computed; `$run.id` is the new run's. Nested runs read their own values as usual.
- **Refusals.** Under the workflow lock and then the failed run's root lock: the run must be a root, live and `failed` (`nested_run`, `test_run`, `not_failed`); not run again already (`already_rerun`, with the rerun's id); and nothing of it may still be in flight (`source_in_flight`): an invocation `claimed`, `sent` or `outcome_unknown`, an unsettled job link, a phone call that has not ended, a started step that has not finished or keeps `stop_unconfirmed`, or an open nested run. Version 1 also refuses a run that stopped inside a rework block (an entered block that did not succeed, `failed_in_rework`) or inside a nested workflow (a nested run that did not succeed or a `workflow` step that failed, `failed_in_nested`): the block's rounds and the child's own writes would have to be continued, not repeated.
- **Who.** The owner, an active deputy through `resolve_operator(..., "rerun_failed")`, or an admin for a service workflow; the role is checked again inside the transaction (`actor_role_in`). A deputy's rerun writes a `workflow_deputy_events` row (`action: rerun_failed`, the new run's id, `detail.source_run_id`) in the same transaction and calls `notify_deputy_action`, so the owner is told. The audit action is `workflow.run.rerun`.
- **While it runs.** Retention keeps a failed run as long as the run that runs it again exists, open or finished (`workflow_retention_pg.py`), so a chain keeps every run back to the first one, whose start time and trigger `$run` reads, while a later one exists; a chain is pruned from its newest run back, one run per sweep. A live rerun whose failed run is gone fails with "the failed run this one continues no longer exists" instead of running every step again. `GET /api/workflow-runs/{id}` returns `console.rerun` for a failed live run (`run_id`, `allowed`, `problem`, `takes_over`), which the web uses to offer the button and list the steps in its confirmation.
- **Model.** `formal/workflows/WorkflowsRerun.tla` checks that a rerun never sends again a write the failed run completed and that a second rerun of the same run is never created.

There is no switch of its own: like every workflow capability it ships under `agent_workflows` (D34).

The executor protocol lives in `src/workflows/engine/executors.py`: `StepExecutor` (agent, human), `ActionExecutor` (plan, send, simulate for `call`), `ApprovalGate`, and a registry. With nothing installed the engine blocks the step instead of guessing; with no approval gate a step that needs approval waits.

**History.** A trigger on `workflow_runs` keeps each workflow's last finished and last successful live root run in `workflow_run_history` (its own row, keyed by the artifact id without a foreign key, not on `workflows`: a run finishes under the root-run lock, and the workflow row is taken under the workflow lock, which comes first, so touching it, or checking a key that points at it, could deadlock against a pause or a handover). It keeps the latest finish even after retention deleted that run. A run stores `previous_success_at` from it when it first starts (`previous_success_recorded`), and `$run.previous_success` reads that value instead of searching the runs on every tick; a run started before this existed, a replay and a nested run inside a replay still search, through the partial index `ix_workflow_runs_live_finished` (`artifact_id, finished_at DESC` over live root runs). The sweep, the `after` schedule's guard and the next-opportunity line read a schedule's last finish from the same row. A scheduled slot the sweep could not start (the workflow paused, no active version, or the previous run still open) is recorded once on the activation (`skipped_slot_at`, `skipped_slot_reason`, `skipped_slots`) and counted in `agnes_workflow_schedule_slots_skipped_total`. `GET /api/workflow-runs/{id}` returns `job` for an open root run: the queue job's `status`, `due_at`, `attempts`, `max_attempts`, `last_error` and `queued_at`.

An agent step stores its agent job's id in its decision (`detail.agent_job_id`) when it starts the agent and reads the job by that id on every check, falling back to the idempotency key only for a step started before.

Runs end `succeeded`, `failed`, `rejected` (an approval was refused or expired), `cancelled`, or stop in `waiting_for_approval` or `outcome_unknown` until someone acts, or in `blocked` until the cause is gone or `workflows.blocked_run_max_minutes` has passed.

**Metrics.** `/metrics` carries `agnes_workflow_runs_open` and `agnes_workflow_runs_oldest_open_age_seconds` by state, `agnes_workflow_outcomes_unknown`, `agnes_workflow_sweep_duration_seconds` and the `agnes_workflow_tick_duration_seconds` histogram; see [Key series](observability.md#key-series).

### Per-step dedupe keys

`dedupe_by` on a call step names the business events it sends, such as a campaign id. A key is stored as notified once the step's write is accepted, and a later run skips the step when every key it names was already notified (decision `deduped: true`).

The keys belong to the step that sent them (source `agnes:step:<step name>` in `workflow_event_revisions`; step names are unique in a definition, and `by` sources cannot start with `agnes:`). Two steps with the same key, such as a Slack message and a Jira issue keyed on one campaign id, each send once, and a rerun after a failure skips every step that already sent and sends the rest. A loop step keeps one key per item, as before.

Keys stored before per-step keys existed sit in one namespace for the whole workflow (source `workflow`), and they keep counting for every step of that workflow, so the upgrade never sends again what was already sent. A claim takes one advisory lock per key for both namespaces and refuses while another invocation holds the key pending in either, so a run that claimed a key in the old namespace before the upgrade is settled there and no other run sends it meanwhile. `by` steps are not affected: they record what was seen, not what was sent.

### Runs list filters and summary

`GET /api/workflows/{id}/runs` and `GET /api/workflows/{id}/runs/summary` share `since`, `until`, `status` and `mode`, applied to the ROOT run's `created_at` (half-open `[since, until)`, timezone-aware, at most 366 days). Status groups: `running` (queued, running, and any open run with a cancel requested, shown as Stopping), `needs_you` (waiting_for_approval, blocked, outcome_unknown, no cancel requested), `failed` (failed, rejected), `stopped` (cancelled), `finished` (succeeded); several groups are ORed. The list's `before` cursor is resolved by id outside the filters, so a run whose status changed still pages; an id of another workflow returns no rows. The list without `since`/`until` is not limited by date; the summary defaults to the 30 days (30 x 24 hours, rolling) before `until`; the web page sends 30 inclusive local calendar days instead and refuses a range over 365 days before asking.

The summary is one SQL statement with a 5 s statement timeout (a timeout is `503 summary_timeout`, never partial totals). Roots are selected once; steps executed and cost are aggregated independently against them, so many steps and many reservations never multiply. Steps run (`steps_executed` in the API) counts `workflow_step_runs` of the root and its nested runs in state running, waiting_for_approval, blocked, failed or succeeded, excluding rows replayed from a saved run (`decision.seeded`) or taken over by a rerun (`decision.taken_over`), the engine's bookkeeping steps (`__input`, `:iter`), pending and skipped steps; a retry is the same row, a loop or branch iteration is its own row. Cost is what the runs cost, as the run view shows it: the settled reservations, over all root runs including test runs and cancelled runs; a reservation still `reserved` or `unknown` is not a cost and is left out, and `cost_final` is false while any is open. It is the lifetime cost of runs created in the window, so the figure can change after the period ends. The average is the total over the number of root runs, six decimals; null with no runs.

## Run history and pruning

TEAG-1344 W12, workflows PRD request T7. The daily `retention-prune` job (`POST /api/admin/run-retention-prune`) also
deletes the detail of finished root runs (`src/workflows/retention.py`, `workflow_retention_pg.py`): the run and, by
cascade, its nested runs, steps, invocations, attempts, receipts, approvals, tasks, reservations, watch items, outbox
rows and inputs. The window is `retention.workflow_runs_days`, read on every sweep: unset keeps runs of service
workflows (owned by `agnes@system.local`) 30 days and people's workflows forever; a number applies to every workflow
and is at least 7 (a smaller one counts as 7); `0` keeps everything. A run is pruned only when all of this holds:

- it is a root run in a terminal state, finished before the window;
- it is not among the 50 newest root runs of its workflow, so the watcher's failure streak never loses its newest
  success;
- it is not the newest succeeded root run of its workflow (per mode), so `$run.previous_success` and the instance
  watcher's freshness survive a long outage of more than 50 failed runs;
- no open run is nested in it, seeds from it or replays it, and no run, open or finished, runs it again, so a rerun
  chain keeps its first run while any later run of it exists;
- none of its actions is still claimed, sent or `outcome_unknown`, so an unsettled write (for example one left by a
  cancel while it was in flight) can still be settled;
- it holds no budget reservation that is still `reserved` or `unknown`;
- no step of it keeps `stop_unconfirmed`;
- the watcher has handled its watch item and no run event to the owner's webhook is still queued;
- its `workflow.run.finish` audit record exists, or the run finished before the audit log's own window
  (`audit.retention_days`, unless `0`), so the record has legitimately expired. A run whose record write failed
  stays until the audit window has passed for it.

The 50 newest are counted per mode, so test runs never push live runs out. Nothing is pruned while workflows are
switched off.

Each batch deletes at most 1,000 runs, up to 50 batches a sweep, one transaction each. The finish records are
matched in one hash join over the `workflow.run.finish` audit rows of the workflows in question, and the references
the delete follows (`seeded_from_run_id`, `replayed_from_run_id`, `workflow_invocations.step_run_id`) are indexed
(migration `0581_workflow_prune_indexes`; on a table over a million rows the migration skips the index and logs the
`CREATE INDEX CONCURRENTLY` statement to run off-peak). Measured on 200,000 finished runs: about one second per
batch, down from 53 seconds without the indexes and with a per-run audit lookup.

Every root run that ends writes the audit event `workflow.run.finish` (`src/workflows/run_record.py`), at the one
place it becomes terminal (`Coordinator.conclude` or `finalize_cancel`): the run, mode, trigger, workflow version,
the identity it ran as (`execution_user_id`), the admin or owner who activated it (`activated_by`), who started it,
the result and error, the start and end, and the provider references of every write it sent (for `app.run_job`,
the job run id). It lives in the audit log under the audit log's own retention. A replay of a pruned run is refused as
`run_not_found`.

## Agent steps

An `agent` step is run by the agent executor (`src/workflows/agent_steps.py`). Each attempt of a step is one governed agent run.

**Before anything starts.** The engine asks the executor for the authority decision (`authorize(ctx)`, an `agent.start` operation for the step name) and launches with the credential subject and the narrowed `limits` it returns. The executor then blocks the step, before reserving anything, when:

- the agent is gone, belongs to someone else, is paused, or its configuration digest differs from the one pinned at activation (the activation's snapshot);
- the limits ask for a sandbox template without an image or not allowed, or the chat provider cannot confine the session (only the `docker` provider can; readiness is red `provider_cannot_confine` on any other, so such a workflow cannot be activated);
- a declared read tool cannot be resolved (below).

**Launch.** It reserves the step's budget bound on the root run and enqueues the existing `agent_response` job with the step's claim. The bound is the smallest of the granted `run_budget_usd`, the step's `budget.usd` (a bounded positive number an agent step may set to lower its bound) and the instance ceiling; with none of them the bound is 5 USD. The granted `run_budget_usd` is the agent's current one composed with the step's `profile`, not the one pinned at activation (`CURRENT_LIMITS` in `src/workflows/authority.py`; the other numeric limits stay the smaller of pinned and current), so raising or lowering an agent's run budget reaches active workflows at their next attempt without a new activation. A borrowed copy keeps its pinned profile, and an unreadable profile falls back to the pinned value. A relaunch that finds the attempt's reservation already made keeps its bound within the reserved amount (`within_reservation`), so a raise between the reservation and the launch never lets a step spend more than it holds. The job key is `wfstep:<root run>:<run>:<invocation>:<attempt>`, so two runs never share a job, and retrying a tick never launches twice. The reservation is found again by the same marker. At dispatch the worker intersects the stored claim with the agent's current limits and the instance ceilings, and refuses a changed digest, so a restriction tightened while the job waited applies.

**Result.** The agent returns JSON for the step's `output_schema`; the engine validates it before any successor is scheduled, and an invalid answer is a failed attempt that the step's `retry` policy may repeat. So is an attempt in which the agent tried a tool the workflow does not allow, even when the answer is valid. The refusal gates (broker confinement, the connected-tool policy and argument rules, write dispatch, the runner's confinement hook) latch the first refusal as `_agnes_step_refusal` (code and tool) in the agent run's `outcome_json`, a key the close path strips from the agent's own answer and preserves across the run's close, and the executor fails the attempt naming that tool. An ordinary tool error the agent recovers from is not a refusal and does not fail the attempt. A reservation is settled only when the agent session is confirmed finished (completed, or a cancel confirmed, not merely requested). It is then settled at what the session spent: the larger of the shared session spend counter, which the broker raises when it prices each completion, and the durable ledger total, which can lag the counter by a flush. When the counter cannot be read (the coordination backend is down) or the ledger read fails, the cost is not known yet and the reservation stays uncertain; the workflow sweep tries again. Until the session is finished the reservation stays uncertain, and when the run ends, fails or is cancelled the engine applies the same rule once more to each uncertain agent reservation of the run. A session that never started settles at zero, and so does a reservation whose agent run was never created an hour after it was made, since the run row is written with the job. The reserved bound is an internal guard, not a cost: the step starts only when its whole bound fits under the run's cap on top of what the run has spent and what its open steps hold, and settling releases the rest for later steps. A run shows only settled costs. The broker caps a session at the lower of the claim's bound and the agent's current `run_budget_usd` using recorded spend before each completion, bounded also by the current instance ceiling, and it lowers each completion's `max_tokens` so its input plus the longest answer fits what is left (`app/api/broker_answer_cap.py`); when not even a 1,024-token answer fits, the completion is refused with `run_budget_exhausted`. The input is first bounded by its UTF-8 size (images at 1,600 tokens, 1,024 more when tools are sent), which over-counts; when that bound does not leave room for the requested answer, the broker asks the same upstream for the exact count (`/v1/messages/count_tokens`, or Vertex `count-tokens:rawPredict`) and caps by it, keeping the size bound when the count fails or the route has none (the dispatcher and the OpenAI-compatible wire). The tokens the session's previous completion of the same model left cached (`agent-run-cache-prefix:{session}`, read plus written, kept 5 minutes) are priced at the cache-read rate and every other input token at the higher of the input and cache-write rates. What is left can still be passed by two completions of one session in flight at once, since each is capped against spend recorded before it, and by a cache entry the provider drops early. An attempt that stops this way (a budget refusal, or a capped completion that ended on `max_tokens`, both recorded per session by the broker) fails with `step_budget_reached`, not retried, and its decision carries `budget` (the limit, which limit it was, the spend and what one answer of the model can cost) and the raw answer. The run's outcome record carries a provenance label (the step, its read tools and their source labels) for the disclosure checks. A reservation left unknown by a cancel is settled the same way by the workflow sweep once the agent session is confirmed finished, even after the run has ended. A completion already in flight when the reserved bound is reached can still finish, but its answer was cut to what was left when it started, so it overspends only when it ran alongside another completion of the same session, settled at its actual cost.

**Confinement.** The session runs with the profile `workflow-step`, a stricter form of the action-mode confinement: no shell, files, web, delegation or wallet tools, and no `data_apps`, source-control or `foundation_mcp` tickets. The claim lives on the session row, written by the server; the broker never takes a client flag. On every broker call (`require_broker_ticket`) and every connected-tool call the claim is checked against the database: the `agent_workflows` switch is on; the run, its root run and every ancestor run's workflow are running, not cancelled, not paused, at the epoch the run started with and on an active activation; and the step still has this attempt open. Only the `main` and `mcp` legs are served, `/agnes-api` replays and `/agnes-foundation` are refused as in action mode. A connected tool is callable only if it is in the claim, not mutating, and listed in the agent's current action policy. An agent without an action policy, or with an emptied one, has no tools in a workflow step, as in action mode. Where the agent's policy fixes or limits an argument, that rule still holds. Where the contract declares a destination (a project) the tool is pinned to the value in the step's input on the upstream tool's real argument (`project` for `list_issues`, `projectId` for `list_comments`), and the other parent selectors of `list_comments` (`issueId`, `documentId`, `milestoneId`, `initiativeId`, `statusUpdateId`, `statusUpdateType`) may not be set. The broker reads the session once per request, together with the step's liveness, and passes the session to the replayed tool call, and the check that runs immediately before the tool is called reads the step's liveness again instead of trusting the earlier result; if that read fails the request fails as it always did, and sessions that are not workflow steps take no extra lookup.

**Tools.** A read contract named in a step's `tools` reaches a connected MCP tool through the contract registry. Each read contract declares its upstream tool name (`linear.read_issues` is `list_issues`, `linear.read_comments` is `list_comments`). The step may call the registered, enabled tool of that name with a read-only hint and no write effect on the connection the activation pinned for the contract's provider (exact source id), and only if that connection signs in with each person's own account. Anything else blocks the step. A tool registry entry needs its read-only hint set (`agnes admin mcp tool update`) before a step can use it.

**Reading what an edit stopped.** `GET /api/v1/agents/{id}` (owner or admin) carries `workflows_using`: the live activations whose snapshot holds that `agent_id`, each with its workflow, version, steps and `stopped` (the pinned `agent_digest` no longer equals `rights.agent_digest` of the agent now, the comparison the run makes), plus `hidden_count` for workflows the viewer cannot open. `GET /api/workflows/{id}` carries `agent_changes`: the steps of the active version whose pinned agent was edited or deleted. Both come from `src/workflows/agent_use.py`; test snapshots and superseded activations are never listed. `GET /api/workflows` carries `agent_stopped` per row, computed for the whole page in one batch (`stopped_artifacts`), which the list marks.

The agent's instructions are read at the moment the configuration digest is verified and stored in the claim; the sandbox uses only those. The digest is checked again at dispatch. The digest function belongs to the authority slice (`src.workflows.rights`); if it cannot be loaded the step is blocked and a dispatched job is refused. For an agent whose instructions come from an artifact, the digest includes the artifact id, version and content hash, so editing that artifact blocks the step with a reactivation notice until the workflow is activated again.

### Step network

Part of the workflows feature, with no switch of its own (decision D34: the whole feature sits behind
`agent_workflows`, and `agent_workflows_engine` for runs without the surfaces). Whenever a workflow runs, an agent
step reaches only the hosts its workflow declares; it never uses the instance-wide sandbox network
(`chat.docker_egress_mode`). Where that cannot be enforced, readiness is red and the step does not start (see
*Failure is closed* below).

**Where the list comes from.** Only the step's own `profile.egress_allow`, never the agent's profile alone. Each host
must be among the agent's own `egress_allow` (validated at save and at readiness, `profile_widens_agent`), which the
operator caps with `agents.execution.allowed_egress_hosts`. At launch the executor intersects the step's list with the
limits the authority returned and stores it in the step claim (`network`); at dispatch the worker intersects it again
with the agent's current profile, so a host the agent or the operator withdrew is gone before the sandbox starts. A
step without a list, or with `sandbox: {network: none}`, gets an empty list: no internet. Hosts are DNS names, a `*.`
prefix covers subdomains but not the bare name. A step lists at most 20 hosts, the sidecar's own limit
(`services/apps_runner/step_network.MAX_HOSTS`, which the validator reads), so a step that saves can always start;
more is `too_many_egress_hosts` at save.

**How it is enforced, per attempt.** The chat manager passes the claim's list and a lease end to
`DockerSandboxProvider.spawn(step_network=...)`. The apps-runner sidecar (`services/apps_runner/step_network.py`), the
only process holding the Docker socket, then creates for that one sandbox:

- an `internal` Docker network `<sandbox>-net`, with no route out;
- a proxy container `<sandbox>-egress` from the sandbox image, running the stdlib egress proxy
  (`services/egress_proxy/step.py` on top of `authz.py` and `proxy.py`, the same code the chat allowlist proxy runs),
  attached to that network and to `chat.docker_network`. It allows the listed hosts on ports 80 and 443 with the
  post-resolution address check (private, loopback and metadata ranges refused), plus exactly the `host:port` of
  `AGNES_SERVER`, the only private address it lets through, so the in-sandbox relay still reaches Agnes. It runs as
  `nobody`, read-only, with no capabilities, 64 MB and a quarter of a CPU. It answers only clients from
  `<sandbox>-net`: the sidecar passes that network's subnet in `STEP_EGRESS_CLIENT_NETWORKS`, and a connection from
  any other address, such as one from `chat.docker_network` (which the proxy joins as its route out), is closed
  before a byte is read. It still listens on every interface, because its address on `<sandbox>-net` is assigned only
  when it starts, and pinning one would need a subnet the sidecar picks itself.
  It also binds each request to the name it was opened for, so an allowed name cannot front another site behind the
  same CDN or ingress: a `CONNECT` tunnel must open with a TLS ClientHello whose server name (SNI) is the `CONNECT`
  host (no SNI for an address), plain bytes are tunnelled only to the Agnes address, and then the first request's
  `Host` must name it; a plain `http://` request needs exactly one `Host` header naming the requested host. Later
  requests on a kept-alive plain tunnel to the Agnes address are not parsed; plain HTTP there reaches the app itself,
  not a shared ingress;
- the sandbox itself on `<sandbox>-net` only, with `HTTP(S)_PROXY` pointing at that proxy and `NO_PROXY` loopback only.
  A program that ignores the proxy settings has no route at all.

**Lease and end.** A confined step's session is not kept warm after its run: when its last sink goes (the agent
answered, failed or was cancelled), the chat manager kills it as soon as the bound turn is settled instead of pausing
it, and removing the sandbox removes its proxy and its network in the same sidecar call (measured locally: gone
within a second of the run ending, 1.8 s after a cancel). The proxy also carries a lease end (`max_run_minutes` of the
step's limits, 120 minutes when there is none, never more than the sidecar's 24 hours), counted from when the step's
session started, so a sandbox started again for the same attempt keeps the first end and one started after it is
refused: at that time it refuses new connections, closes the open ones and
exits, so a sandbox that outlives its removal has no network either. Leftover proxies and empty step networks of the
same instance (label `agnes.instance`) are swept on the next confined spawn; another instance on the same Docker
daemon keeps its own.

**Failure is closed.** Readiness probes the sidecar (`GET /sandboxes/<probe>/status`, 3 seconds) and is red
`step_network_unavailable` (an operator fix) when it does not answer or does not report the `step_network`
capability, and red `provider_cannot_confine` on a provider other than `docker`. At launch, a sidecar without the
capability, a network or proxy that cannot be created or does not report ready within 20 seconds, or a provider other
than `docker` means the sandbox is not started in another network and the attempt fails (retryable) with the reason. A confined step never runs on an agent's computer,
even when the agent has one; it runs in a docker sandbox.

**Reading pages.** A step with a non-empty list gets one more tool in its `agnes mcp` server: `web_fetch(url)`
(`cli/mcp/step_web.py`), registered only in a confined workflow-step session. It reads one page with `GET` through the
step's proxy: `http` or `https` on the default ports, no user info, no cookies, redirects re-checked (at most 5), HTML,
text or JSON only, at most 2 MB, title plus the first 20,000 characters of text, marked as untrusted. A site's own error page,
a plain-text 403 included, comes back as the page with its status; only the proxy's own `egress denied:` answer counts
as a refusal. A host outside the list, or a connection the proxy refuses, is answered with an `egress_refused:` error; the chat manager latches that
result as the step refusal `egress_refused`, so the attempt fails like any other refused tool.

**Validation and disclosure.** A step with a non-empty `egress_allow` makes the workflow one that reads web pages:
every outside write needs `approval: person` (`web_write_needs_person`), and each host is a `web` source in the
disclosure pairs the owner acknowledges at activation, including through nested workflows.

**Cost.** One proxy container (about 30 MB resident) and one Docker network per running agent step. Docker's default
address pools hold about 30 bridge networks; when they are exhausted a step fails to start with
`step_network_failed`, chat sandboxes are not affected.

## The workflow watcher

One watcher per person, built on the personal artifact agent (its binding, model policy, spend ledger and batch window; no second engine). It watches the workflows the person owns and, for notifications, the ones they are an active deputy of.

| Part | Rule |
|---|---|
| Inputs | When a live root run reaches `failed`, `blocked` or `outcome_unknown`, the engine writes a watch item in the same transaction as the state change. Test runs and nested runs are not queued. A blocked run of a paused workflow, or a run that has moved on by the time the batch is handled, is dropped without a notice. |
| Counter | After a run fails, and again on every `workflow-sweep`, the workflow lock is taken and the consecutive `failed` live root runs are counted back from the newest, ignoring cancelled and rejected runs, open ones, runs that failed only because a send was not sent (`not_sent`) and runs that ended because another version was activated or the workflow was deactivated while they were open (`activation_replaced`, set when the run's activation no longer runs and every authority epoch in its chain is still current); a `succeeded` run ends the count, so a workflow pauses after N consecutive failed runs with no successful run after them. At `watch.max_failures` (default 3) the workflow is paused with reason `failure_threshold`, which an owner or an active deputy may resume. The count starts again after a pause (`failure_streak_reset_at`). A failing counter never fails the run; the sweep repeats it. |
| Batching | The sweep queues one `workflow-watch` job per owner once their oldest open item is older than the personal agent `batch_window_minutes`. The job handles up to ten items and marks them handled only after the notices went out; an item older than three days is dropped. |
| Explanation | Needs an active personal agent whose switch, audience and model policy allow it; otherwise the notice carries the recorded error only. One Messages call with no tools, after a spend reservation on the owner personal agent budget. The run records are sent inside `<untrusted_run_data>` and the reply is parsed as data: only text for known run ids is kept, clipped, and sent as plain text. |
| Notice | One inbox item per person and batch (owner and deputies still active at that moment), keyed by the batch contents so a repeat does not toast twice. |
| Draft | The reply may carry a full corrected definition for one failed workflow. Code saves it as a new version through the normal update path only if it validates, differs from the head and is identical to it once the agent steps' `task` and `input` and every `description` are set aside, so bindings, consents, trigger, budget, watch, control flow and every call step stay as they are. The watcher never activates, approves, resumes, reruns, resolves an unknown outcome, changes a consent or calls a tool. |
| Switch off | Nothing is counted, queued or sent; open items are dropped once they are three days old. |

### Service workflows: errors by code, alerts to admins

A Service Workflow (owned by the Agnes system identity) has no person to notify and must not stop for an
upstream outage, so `src/workflows/instance_watch.py` replaces the counter, the watch items and the owner notice
for it. Regular workflows keep the rules above.

| Part | Rule |
|---|---|
| Error code | An action reports a code with the error: `SendResult.error_code`, `AsyncObservation.error_code`, `StepFailed`/`StepBlocked.error_code`, `AuthorityVerdict.code`, or the `code` of an `ActionRefused`/`ActionBlocked` it raises. The engine keeps it on the step and writes it to `workflow_runs.error_code` with `error_at` whenever the root run becomes `failed` or `blocked`. An authority refusal blocks the run whatever its class. |
| Class | `classify()` in `instance_watch.py` holds the table. Transient (the upstream or the runner is down, the job failed or timed out, an action switch is off, a database read before the job start or of the authority failed: `link_lookup_failed`, `start_check_failed`, `authority_unavailable`, `plan_changed`): no pause. Lasting (the grant, the service account, the job, its own schedule or its parameters changed, the definition or authority changed): pause. A code not in the table, or no code, is unknown and handled as lasting. `workflow_paused` (the engine's own block while the workflow is paused) and `activation_inactive` are ignored, and a failure of a run whose activation was replaced (an admin activated another version) never pauses the current activation; an `outcome_unknown` run is still alerted. |
| Pause | The first lasting or unknown failure pauses the workflow with reason `failure_threshold` and writes `workflow.pause` with `class` and `code`. The read of the latest run and the pause share the workflow lock; a run counts only if its `error_at` is after the last pause, so resuming does not re-pause on the old error but the same refusal after the resume does. |
| Alerts | Through `report_problems` (inbox of every admin, the instance alert webhook once per new key, through the `service_problem_posts` outbox that the worker's `service-problem-posts` job retries, see *Service problem posts* in `docs/api-reference.md`): source `workflow:<id>`, key `outage` whose title says failing or result not known, and key `paused` once the watcher pauses it, which replaces `outage` and posts to the webhook again, so a team that reads only the channel learns that the schedule stopped. A paused workflow keeps its `paused` alert even when a run that was already going ends successfully after the pause. A child job that reports its own `run_failure` (`PUT /api/service-problems`) opens `outage` at once when nothing is open; the run's end then updates or closes it. When the outage is open and the last success (or the activation, if it never succeeded) is older than `workflows.instance_freshness_minutes` (default 60), source `workflow-stale:<id>` raises the escalation and the webhook fires again. Only a successful run, a trashed or deactivated workflow, or one that is no longer a Service Workflow closes both; a resume alone does not. |
| When | After a root run of a Service Workflow becomes `failed`, `outcome_unknown`, or `blocked` with a new code, and on every `workflow-sweep` for the ones whose latest run is failing or that have an open alert, so a lost inline check is repaired by the sweep. |

## Call actions and approvals

A `call` step is run by an action executor per contract (`src/workflows/actions/`). Planning renders the input,
refuses unknown or empty fields, re-checks that every destination is the fixed value or the binding fixed at
activation (a value taken from a step's output is refused), finds the workflow's `connection` binding for the
provider, enforces the disclosure rule against the pinned definition and calls `authorize_operation`; the
engine then plans the invocation and claims, sends and records the receipt. Sending re-runs the planning and
refuses when anything changed. Linear and Slack go through the connected MCP source with the credential
subject the authority decision names; `artifact.update` goes through `ArtifactsService` as that subject and
records the version it wrote against the invocation (`workflow_event_revisions`), so a keyed resend finds the
version it already wrote. A `note` over 200 characters (a templated one that pulls in a step's output, say) is
shortened while planning to at most 200 characters ending in an ellipsis, so the approval shows the note that is
written and a resend plans the same text.

Disclosure at dispatch: every write to an audience is checked against the pinned definition. A source and
destination pair that `supported_disclosure_pairs()` does not list blocks; a supported pair needs an
acknowledgement recorded at activation.

The owner acknowledges per destination, not per pair. Readiness (`_disclosure_checks` in
`src/workflows/readiness.py`) groups the required pairs by their resolved destination into
`disclosure.acknowledgements`: each has an `acknowledgement_id`, the hash of the destination and the sorted set
of its resolved sources, so adding a source to a destination gives it a new id and the old acknowledgement no
longer covers it. One `disclosure_unacknowledged` check per destination has that id as its subject. Activation
accepts an `acknowledgement_id` or the `pair_id` of each pair (the older form); a destination passes when its
id is given or every one of its pairs is. The activation still records one entry per pair, with its
`acknowledgement_id`, so the check at dispatch and acknowledgements recorded before the grouping are unchanged.
Source labels (a registered table's display name, an uploaded file's table by the file's name, a collection's
name) are wording only and never part of an id.

Approvals: `none` asks nobody and the checks still run. `agent($bindings.x)` opens an approval, starts a
tool-less approver run of the named agent with a fixed policy text (`approver-policy-1`) that sees only the
canonical action, destination, evidence digests and policy, treats the payload as untrusted, and answers allow
or deny with a reason. The call runs with thinking off and at most `APPROVER_MAX_TOKENS` (600) output tokens, so a
thinking model spends them on the answer (TEAG-2660: Haiku 5.5 on Vertex spent the earlier 300 on thinking and the
answer was cut off). A malformed answer, a failed call, a paused approver, an action too long for the approver's cost
limit and a run budget with no room for it are not a denial: the agent stage stays `pending` with `decision_code`
`approver_unavailable` and the reason, nothing is sent, the step waits for approval, and the owner and active deputies
get one `workflow_approval` Inbox item per failed attempt ("The approving agent … could not answer because of an
error"). They answer with `POST /api/workflow-approvals/{id}/decision` and `decision` `retry` (the agent is asked
again on the next tick) or `hand_to_person` (the stage becomes `escalated` with `decision_code` `handed_to_person`;
when the next stage is a person's the run goes on to it, otherwise a person approval opens in the agent's place for
the step's escalation person or, without one, routed to the owner). Interactive session only, owner or active deputy,
recorded as a deputy event when a deputy answers. The stage is listed for them in `GET /api/workflow-approvals` with
`approver_unavailable` (`agent_name`, `reason`) and shown on the run page, the approval page and the Waiting for you
tab; it expires like any other approval. A denial stops the action and tells the owner.
`person` approvals are decided in the web app by the named person, or by the owner or an active deputy when
the approval is owner-routed; the decision names the `payload_hash` the person reviewed. A stage opens only
after the previous one approved. When a `person` stage opens, the named person (or, owner-routed, the owner and
every active deputy) gets a `workflow_approval` notification in "Needs you" linking to the approval's own page,
`/workflow-approvals/<id>`, which needs no access to the workflow (the notifications API derives that link from the
notice's `target_id`, so notices stored with the older workflow-tab link open it too); a decision resolves it at once and the sweep resolves the rest once the row is no longer pending or has
expired. The approval itself shows the exact content taken from the waiting step. Approving and rejecting are
interactive-session only on purpose.

Where each value comes from: every approval item and detail carries `origins`, one entry per input field of the action (`field`, `declared`, `sources`), read by `src/workflows/field_origins.py` and computed on the server, never in the browser. It reads the definition pinned to the approval's own run (`workflow_engine_repo().definition_for(activation_id)`, never the current workflow), only when the pinned `definition_digest` equals the version digest, the step exists there as a `call` step and its contract is the invocation's; any disagreement, or a missing step row, gives `origins: null`. It is returned only together with `content` (verified against `payload_hash`) and is cleared with it when the approval is no longer pending. A source is one of: `fixed`, `binding` (name and kind), `step` (name, path and the kind of step that produces it; only an `output` path of an agent step reads "written by the agent in step X", a `state` path reads "from the state of step X"), `run_input`, `run`, `loop` (the item, or the round number of a `while` loop, resolved against the nearest enclosing loop), `rework` (reason, rejected draft, rejected step, round), `unknown` and `added`. A string that is exactly one reference has that source; text around references adds `fixed`; nested objects and arrays list the sources of every element, so a mixed recipient list shows all its sources without saying which address came from which. Fields in the verified payload or destination that the input does not declare (the email sender person, the SMTP from address, reply addresses, the connection and tool of a connected action, defaults such as `top_k`, an omitted `cc`) are listed as `added`, with `by` saying whether Agnes took them from the email sender binding, the connection binding or its own configuration. The text is a declaration of where the workflow takes each value from, not a record of what ran, and it changes nothing that is hashed, sent or shown to an approver agent. An approver without access to the workflow still sees the binding names, step names and field paths this one step refers to, as plain text: no definition, no other bindings, no prompts and no values. When the list is cut at 50 fields a final `more_fields` entry says so. `connection_binding` is used only for a connected action whose definition has a connection binding named after its provider, otherwise a `connection` destination key reads `agnes`; a loop alias shadows `$rework` and `$run` as the evaluator does, and `$rework` outside a rework block is `unknown`. The run console detail carries the same list for every call step of the root run (`console.field_origins`, keyed by step name, empty while `agent_workflows` is off), shown in the step side panel as "Where the values come from".

`GET /api/workflow-approvals/{id}` (`app/api/workflow_approvals.py`, `approvals.view_approval`) returns one
approval to exactly the people `approvals.visible_to` names, checked before anything is read: the named assignee
and nobody else when there is one (not the owner, not a deputy), otherwise, for an owner-routed approval, the
owner or an active deputy of the workflow the invocation belongs to. That is the scope `notify_approvers`,
`decide_by_person`, the repository's eligibility check and `pending_for_user` all use, so for a nested workflow
the child's deputies, not the root's, are asked. Anyone else, and a missing id, get the same `404`. The state is
effective: a pending row past `expires_at` reads `expired` before the sweep runs, and `content` is returned only
while the state is `pending`. `workflow_url` is the workflow tab only when the reader may open the workflow
(read level, or an active deputy of an artifact that is not in the trash), else null. `content` is checked against
`payload_hash` for the payload only; the destination and evidence digests in it are shown as stored, so do not
describe the whole object as verified. Deciding compares `expires_at` with the database clock after the locks are
taken, so a request that waited on a lock across the deadline is refused.

Human tasks: a `human` step is run by `HumanStepExecutor` (`src/workflows/human_tasks.py`), installed next to
the agent executor in the `workflow-run` job. The first pass opens one row in `workflow_human_tasks` for the
step run (a unique key, so a repeated pass finds it), with the assignee resolved from the pinned person binding
(never from a model; for `human: $run.starter`, the run's `initiator_user_id` when it is a person, which a
nested run inherits from its parent, else the `fallback` binding, else the owner), the rendered `task` text (at most 10,000 characters; a longer rendered text is cut and ends with a line saying how long the full text is, while a literal `task` over the limit is refused when the definition is saved), the same task split into passages and labelled values (`task_parts`, from the template's `Label: $ref` lines, resolved with the same references; `src/workflows/task_parts.py`; null when the template has no such line, the parts would not fit the same limit or the text was cut, so every client reads the same shortened text), the answer schema, the authority
epoch and an expiry of `workflows.approval_ttl_hours`, the step deadline or the root run's `budget.minutes` deadline, whichever is earliest. Every pass
returns `StepWaiting("human")` while the row is open, `StepDone(answer)` once answered, and a non-retryable
`StepFailed` when it is expired or cancelled. The Inbox item is a `workflow_task` notification in "Needs you"
that the sweep resolves once the row is no longer open. A test run assigns the task to the run's initiator.
With `answer: none` (validator: only `required` or `none`; `none` refuses `output_schema` and `checks`, code
`invalid_answer`, and gives the step an empty closed output, so `$step.output.<field>` is `unknown_output_field`)
the step returns `StepDone({})` at once with a hook for its finish transaction (`StepDone.in_txn`): the row in the
state `delivered` (migration `261203_wf_task_delivered` adds it to `ck_workflow_human_tasks_state`), the
`workflow_message` Inbox item, which is not in "Needs you", and the step's end are written in that one transaction
(`finish_step`), so no state exists in which the message is delivered and the step is still open, or the step is
done and the person was not told. When that transaction fails, nothing is stored: a lost database connection is
retried with the tick like any other (`RETRIED_BY_THE_SWEEP`), any other database error fails the step with a fixed
reason (`StepNotStored`), never the database's own text. The Inbox item's text, which names the workflow, is read
before the transaction, so the hook uses only the transaction's own connection. The live push to the person's open
pages happens after the commit (`StepDone.after_commit`) and is best effort. The run never waits, no `task_waiting`
event is queued and the row is neither listed by `/api/workflow-tasks` nor answerable (`409`). The assignee still
opens it with `GET /api/workflow-tasks/{id}` and `/workflow-tasks/<id>`, which shows the text and that no answer is
needed. The migration's downgrade
turns `delivered` rows into `cancelled` and marks them in `idempotency_key`, so upgrading again restores exactly
those rows and leaves cancelled questions alone. In the editor, choosing *No answer, only a message* on a step that
has answer fields, checks or an escalation removes them in the same edit. The **Answer** select shows *The person
answers* for a step that leaves `answer` out and writes no `answer: required`: picking that option removes the key.

**Escalation of an unanswered question.** A `human` step that waits for an answer may carry
`escalate: {after_hours, to, mode}` (schema: `after_hours` a whole number from 1 to 720, `to` and `after_hours`
required, `mode` `add` or `hand_over`, `add` when left out; validator code `invalid_escalate` when the step has
`answer: none` or `to` is neither `manager` nor a `$bindings.<person or role>`). When the task is opened the executor
stores `escalate_at` (opening time plus `after_hours`; null for a test run and when it would fall at or after the
task's expiry) and returns `StepWaiting` with `resume_at` at the earlier of `escalate_at` and the expiry. The first
pass at or after `escalate_at` resolves the second person once: `to: manager` asks the People directory for the
manager of the assignee through the same resolver as the role address `manager:<email>`
(`role_bindings.role_holder_user_id`, audited as `workflow.role.resolve`), `to: $bindings.<name>` resolves the person
or role binding as a `human` step does. `WorkflowHumanTasksPgRepository.escalate` then records `escalated_at`,
`escalated_to_user_id` and `escalation_mode` in one update that only matches an open, not yet escalated, not yet
expired row (migration `261203_wf_task_escalation` adds the four columns and the partial index
`ix_workflow_human_tasks_escalated_to` over the second person of open questions, so `pending_for_user` reaches both
people through an index and never scans the open backlog), so a question is escalated one level and
once. `may_answer` and `pending_for_user` read those columns: with `add` the assignee and the second person may
answer and the first answer closes the task; with `hand_over` only the second person may, and the assignee's
"Needs you" item is resolved as handed over. Who may open the question is `may_view`, the assignee or the second
person whatever the mode; the page's entity guard (`_workflow_task_visible` in `app/web/spa.py`), `view_task` and the
push target all use it. An account merge treats the second person as it treats the assignee: the reference moves
with an active account and stays with an account deactivated before the merge (`GRANT_LABELS` in
`src/accounts/merge.py`). The second person gets a `workflow_task` notification
("A workflow question was escalated to you"), the assignee a `workflow_task_escalated` one; both open
`/workflow-tasks/<id>`, and `GET /api/workflow-tasks/{id}` returns `can_answer` (true only for an open, unexpired
question the caller may answer) and
`escalation: {mode, escalated_at, first_person, second_person, yours}` to either of them. The expiry is not moved:
an unanswered question still expires, fails the step and counts as a failed run. When nobody can be resolved (the
People section is off, the directory names no active manager, a role nobody holds, an inactive person, or the second
person is the assignee) the row is still marked escalated with no second person, the task stays with the assignee
and the workflow's owner gets one `workflow_task_not_escalated` notification that says why. Workflow approvals are
not escalated this way. In the editor the setting is three catalogue fields of the `human` kind,
`escalate.after_hours` (a number with the schema's limits), `escalate.to` (a binding field of person and role
bindings with the fixed option `manager`, without the binding the step itself asks) and `escalate.mode` (a
select), placed right after the Answer select, which decides whether they exist, and drawn as one control
(`escalateControl` in `web/src/features/workflows/editor/fields.ts`): the last two show only while the hours are
filled in, filling in the hours writes the whole `escalate` object in one edit (`to: manager` unless another is
picked), emptying them removes the key, and opening the panel writes nothing. The empty hours field shows *Never*
as its placeholder (D98) and a read-only panel says *Never* in its place; the range is stated only by the message
for a value the schema refuses, "Set whole hours from 1 to 720" (`_schema_issues`). A step with `answer: none`
gets none of the three, and when choosing *No answer, only a message* removes answer fields, checks or an
escalation, the panel shows a note naming what was removed until the step waits for an answer again or the note is
dismissed (`useRemovedWithAnswer`). So that these fields are never covered, the designer's bar and the designer
docked at the bottom end at the left edge of an open step panel: the editor reports the width the panel covers
(`useDesignerCover`) and `WorkflowDesigner` moves the dock's right edge by it; a panel that opens under the
diagram and the designer docked on the right are unchanged.

Answering is `POST /api/workflow-tasks/{id}/answer` in an interactive session by the assignee only (no owner,
deputy, token or agent path; after an escalation, whoever `may_answer` allows): under the root-run lock the row must
be open, unexpired and the caller the assignee, the answer must be an object that is storable and fits the schema, and it is saved once; a
second concurrent answer gets `task_closed`. The run is kicked after the commit. Cancel (`cleanup`), handover
(`void_open_tasks_in`, same locks as approvals) and the sweep's expiry close open rows; expiry also ends the
step.

Trust in an agent step's `task`: a reference to `$bindings.*` is written into the
instruction as authored. Anything under `$run.input` (a webhook payload, or what a parent workflow passed to a nested one) is treated like a step output below. Any step output (`$<step>.output...`: a
person's answer, another agent's result, an action or provider result, a nested workflow's output) is never
written into the instruction; the task shows `[value N]` and the values follow in a block marked as content,
never instructions, as `input` does. A person's answer also adds `person:<user id>` to the step's provenance
sources. Downstream actions (Slack, Linear, artifacts) send step outputs as written: sending that text is the
purpose of the step.

Settings (`/admin/server-config`, read on every use): `workflows.person_wait_recheck_minutes` (default 15, 1 to 60) and `workflows.run_slots` (default 2, 1 to 16), see *Wake* and *Lane* under [The engine](#the-engine); `workflows.blocked_run_max_minutes` (default 1440, that is 24 hours; 1 to 43200) is how long a run may stay blocked before it fails (see *Blocked runs* under [The engine](#the-engine)); `workflows.approval_ttl_hours` (default 72, 1 to 720) is how
long an approval stays open; `workflows.approver_budget_usd` (default 0.05) is the most one model's answer to an
approver check may cost. The cost bound counts one input token per byte of the approver's whole request, plus fixed
framing, at that model's price; a longer action is denied without asking. The run's budget reserves the bound of
every model the route may try (the routed model, its cascade and fallback), summed, so adding a fallback model does
not make a short action too long to check. The reservation is settled at the usage
the model reports; when the provider reports none, or the model has no known price, it stays an uncertain
charge (still counted) and no estimate is ever written as actual.

Decisions worth knowing:

- An approval is approved or rejected, never edited. To change content, reject it and fix the definition.
- A rejection reason is stored on the approval (`decision_reason`, at most 2,000 characters, control characters
  removed), shown to the owner, and fed to a rework block as data (see Rework loops). A person must give one when
  the action sits inside a rework block.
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
  after the fixed policy. The approver is advisory: its prompt is not enforced to be stricter than the fixed
  policy, so an approver's allow is a model's judgement, never the only stage for mail, and its denial rate should be
  reviewed before broad use. The verdict is stored on the approver run in
  the same update that finishes it, and recovery uses that stored verdict.
- Upstream failures keep the connector's scrubbed diagnosis (error class, HTTP status, scrubbed message).
- A nested workflow that fails validation or calls a contract that no longer exists is an unidentifiable source.
- Upstream tool names: Linear `list_issues`, `list_comments`, `save_comment`; Slack `slack_read_channel`, `slack_send_message`; Jira `createJiraIssue`, with `getJiraProjectIssueTypesMetadata` and `getJiraIssueTypeMetaWithFields` for readiness.
- **Jira.** `jira.create_issue` takes `project` (a `$bindings.<name>` of kind `jira_project`, never a literal), `summary` (at most 255 characters) and an optional `description`. The binding value is `<site id>/<PROJECT KEY>/<issue type name>`, so the site, the project and the issue type are fixed in the definition (the design called for pinned ids; the Atlassian tool takes a project key and an issue type name, so those are pinned and readiness resolves the type id) and cannot come from a step's output. The connection is the binding named `jira` of kind `connection`, the Atlassian source, used with the credential subject like any other owner connection, and the tool needs a mutating grant. A reply is accepted only with an issue key; `errors` or `errorMessages` is a refusal; anything else is an unknown outcome and is not retried (retry `once`). The receipt's provider reference is the issue key. A test run simulates the call and does not reach Jira. Readiness reads the issue type's fields and refuses a type that requires fields other than summary, description, project, issue type and reporter (a required field with a default value does not count). If the issue type requires a description, readiness is red unless every step for that project gives a non-blank `description`, and dispatch rejects a missing one; if Jira cannot be asked the check is unknown. Disclosure: a Linear project read together with a Jira project write is a supported pair that the owner acknowledges at activation.

## Recipients from data (`agnes.recipients`)

PRD slice W89, decisions D21 and D37. The author writes a query that returns the people to contact; Agnes runs the
rest of the workflow over that list. This is the one place a destination comes from data: everywhere else
`destination_from_data` still refuses it, and an agent's answer never chooses whom a workflow writes to.

```yaml
- debtors:
    call: agnes.recipients
    input:
      sql: "SELECT customer_id, name, contact_email, amount_due FROM finance.overdue"
      key: customer_id
      email: contact_email
      name: name
      max: 50
    approval: person($bindings.sender_person)
- remind:
    for:
      in: $debtors.output.recipients
      as: debtor
      max_iterations: 50
      do:
        - draft: {agent: $bindings.writer, task: "...", input: {amount: $debtor.amount_due}, output_schema: {...}}
        - send:
            call: email.send
            input: {to: [$debtor.email], subject: $draft.output.subject, body: $draft.output.body}
            approval: agent($bindings.reviewer)
            dedupe_by: $debtor.key
```

- **The step.** `agnes.recipients` is a data read like `agnes.query`: the SQL is fixed in the definition, its tables
  are pinned at activation, and it runs with the owner's data access. `key` names the column that identifies a
  person, `email` and/or `phone` the address columns, `name` an optional name column, and `max` (1 to 500) the most
  people one run may contact. Its output is `{recipients, count, skipped, sources}`; each recipient carries every
  column of its row plus `key`, `email`, `phone` and `name` (normalised: e-mail addresses checked and lower-cased,
  phone numbers in E.164). Rows with no key, no valid address, or a key or address seen before are skipped and
  listed with the reason.
- **The cap.** The effective limit is `max` cut to `workflows.recipients_max_per_run` (instance.yaml, default 100,
  at most 500, read on every run). A list longer than that, or a query result the reader cut short, fails the step
  before anyone is contacted; it is never shortened silently. Readiness is red (`recipients_over_ceiling`) when a
  step's `max` is above the instance limit. A loop over the list may run up to 500 iterations and its
  `max_iterations` must be at least the step's `max` (`loop_shorter_than_list`).
- **One list, approved once per run.** The step needs `approval` with a person. On its first plan the step runs its
  query once and stores the normalised list in the step run's decision (`recipients_snapshot`); every later plan,
  the approval card and the step's output use that stored list, so what the person approved is exactly what the run
  contacts even if the data changes while the approval waits. A rejected list ends the run with nothing sent.
- **Who may be written to.** Only `email.send` `to`/`cc` and `phone.call` `to` take an address from data, and only
  as `$<item>.email` or `$<item>.phone` of a `for` loop whose `in` is `$<recipients step>.output.recipients`.
  At send time the executor accepts such an address only when it is in the recorded, approved list of the same run
  (`recipient_not_approved` otherwise). The authority check sees `data:<step>` for these destinations instead of
  each address and confirms the step's destination is that recipients step.
- **Each message.** With the list approved by a person, each message needs at least `approval: agent(...)`
  (`approval: none` is refused). For `email.send` the list must be approved by `person($bindings.sender_person)`;
  otherwise the usual rule applies and every message needs the sender. Sending in the name of someone other than
  the owner is not supported for recipients from data yet: the sender's consent lists exact addresses, so the
  authority check refuses `data:<step>`.
- **Disclosure.** A data source that reaches these sends is paired with the destination `email data:<step>` or
  `phone data:<step>`, acknowledged by the owner at activation like any other pair.
- **Dedupe.** `dedupe_by: $<item>.key` contacts each key once; put a period into the key in the SQL (for example
  the ISO week) to contact the same person again later. Inside one run duplicates are merged before the list is
  approved.
- **Preview.** `POST /api/workflows/{id}/recipients-preview` (CLI `agnes workflow recipients`, MCP
  `workflow_recipients_preview`, and **Preview recipients** on the step in the web page) runs the query read-only now
  and shows who would be contacted, with the skipped rows and whether a run would fail on the cap. The owner only.
- **Test runs** read the list for real and ask for the list approval (the person who started the test answers);
  the sends are simulated and each shows under "Planned in this test".
- **Not built:** Slack messages to people from data, a do-not-contact list, an instance-wide daily limit for email.

## Start from a form

`trigger: {form: {fields: {...}, by: [$bindings.<person>, ...]}}` starts a live run when a person submits a form. It sits behind the existing `agent_workflows` switch; while the switch is off the form routes, the CLI and the MCP tools answer not found.

- **Fields** are the shorthand field map only, flat: 1 to 20 fields named like bindings, each `string`, `number`, `integer`, `boolean` or a list of allowed words (`[low, high]`); a name ending in `?` is optional. Nested objects, lists and JSON Schema are refused with `invalid_trigger`. The validator compiles the map once; `GET /api/workflows/{id}/form` serves the compiled JSON Schema (strings at most 4000 characters, a required string at least 1) and its digest.
- **Who may submit** is the owner and the people `by` names. At activation readiness resolves each `by` binding to a user id and pins it with the schema digest in the activation's pins (`pins.form`); submit time never resolves an email again. Every `by` person must be an active account (red otherwise), and at submit time the caller must still be an active account in the pinned list.
- **Separation of duties**: a person listed in `by` cannot also be a `person($bindings.x)` approver anywhere in the definition, including `agent(...) or person(...)` (`form_submitter_approves`). The owner may submit and receive owner-routed approvals as with a manual run.
- **Submitting** is `POST /api/workflows/{id}/form-runs {activation_id, input, idempotency_key}` for a person's own credential (an agent or shared-session credential is refused). One transaction under the workflow lock: the active activation must be the one the form was read with (`409 form_changed` otherwise); the caller is rechecked; a run with the same `(activation, form:<caller>:<key>)` is looked up first and returned (`created: false`) when its input digest matches, `409 idempotency_conflict` when it does not; only then the caps apply: per person 3 open and 20 an hour, per workflow 10 open and 60 an hour, counted on live root runs started from the form (`429` with `Retry-After`); then the run is inserted with `trigger_kind = form`, the authenticated caller as initiator and the validated input as `$run.input`, with the budget cap of a manual run. A retry is never refused by a cap. The constants live in `src/workflows/form.py`.
- **`$run.input` stays untrusted** content, never instructions, and a destination is never taken from it (`destination_from_data`).
- **Run now is replaced by the form**: `POST /runs`, `agnes workflow run` and `workflow_run` answer `409 form_required` for a workflow whose active version has a form. A fresh test run needs `input` (checked like a submission, owner only); a seeded test run keeps its seed's input and refuses an `input` (`422`).
- **A submitter sees a receipt, not the run**: `GET /form-runs` returns `{run_id, state, submitted_at, started_at, finished_at}` for the caller's own submissions (the owner sees all). `authorize_run` does not grant the initiator clause for a form run started by anyone but the owner, so run detail, the console and cancel stay with Editors.
- **Surfaces**: `GET /api/workflows/{id}/form`, `POST` and `GET /api/workflows/{id}/form-runs`, `agnes workflow form show|submit|list`, MCP `workflow_form`, `workflow_form_submit`, `workflow_form_runs`; the web page `/workflows/{id}/form` and a Start form on the workflow page for the owner.

## Rework loops

```yaml
- round:
    rework:
      max_repeats: 2
      do:
        - draft:
            agent: $bindings.writer
            task: "Write the brief. Earlier feedback, if any: $rework.feedback.reason"
            output_schema: {text: string}
        - publish:
            call: artifact.update
            input: {artifact: $bindings.brief, markdown: $draft.output.text}
            approval: none
        - announce:
            call: slack.post_message
            input: {channel: $bindings.channel, text: $draft.output.text}
            approval: agent($bindings.reviewer) or person($bindings.boss)
```

- `max_repeats` (1 to 5) is the number of repeats after the first pass, so a block runs at most `max_repeats + 1`
  times. The next rejection after the last repeat ends the run `rejected`, as today.
- Only a rejection of an approval inside the block (by a person, or by an approver agent that answers deny) starts
  another round. A step that fails and an expired approval end the run as before, and an approver that could not
  answer (`approver_unavailable`) holds the stage until the owner tries again or hands it to a person; none of them
  uses up a repeat.
- Every step of the block can read `$rework.feedback.step`, `.reason` and `.payload` (the rejected content), which
  are `null` in the first round, and `$rework.iteration`, the round number as the run page shows it (1 in the first
  round, 2 after the first rejection) with `$rework.max_repeats`. The reason is stored as written and handed on with `<` and
  `>` escaped (never deleted, so a delimiter cannot be rebuilt). In an agent step a reference in `task` becomes
  `[value N]` and the value is listed after the task as content, never instructions; in `input` it keeps its shape
  (`$rework.feedback.payload.text` is the real text) and travels in the input-data block. Other steps (a call's
  input) receive the escaped values as data.
- A block may hold agent, call, human, switch, fork and plain `do` steps. It may not hold a `for` loop, another
  `rework`, a nested `workflow` or a `by` step, and may not sit inside a `for` loop. It needs at least one write
  with a real approval, otherwise nothing could ever reject it.
- Writes inside a block: the brief publication (`artifact.update`, keyed and listed as repeatable) runs in every round
  and publishes a new version each time. Any other write needs an approval and, once accepted, is never sent again:
  later rounds carry its first output forward. If a later round would send different content for it, the step
  fails with `accepted_write_changed`. There are no compensations; an accepted write is not undone.
- Each round has its own step runs (the round is part of the branch and the invocation key), its own invocations and
  its own approvals; an approval belongs to one invocation of one round. Earlier rounds stay as evidence in the Runs
  tab. Every round reserves budget on the root as usual.
- Before round k+1 starts, the engine cleans up round k, and a restart repeats the cleanup. Marking the round
  retiring, voiding its open approvals and cancelling its planned invocations is one transaction under the root-run
  lock (and refuses when a cancel is pending). From then on a claim, an agent request or a step result naming the
  round is refused (`iteration_retired`, `workflow_step_round_retired`). Open agent steps are asked to stop first and
  the engine waits until the agent run is really terminal (`confirm_stopped`), then waits while a send of the round is
  in flight or its outcome is unknown (settle it first). A step whose send was reconciled as accepted is closed
  `succeeded` with its recovered output, so the next round carries it forward instead of sending it again. A stopped agent is
  recognised by its run having ended; an ended run whose sandbox may still be shutting down cannot produce a late
  effect, because every claim, agent request and result of the retired round is refused by the fences above. Advancing
  to round k+1 is one conditional update that checks the cancel flag in the same transaction, so a cancel always wins
  over starting the next round.
- "Run from this step" (a seeded test run) may not start inside a rework block.
- A person who rejects an action inside a block must give a reason (`reason_required` on the approval item);
  `decide_by_person` refuses an empty one with `reason_required`.

Approver verdicts: with `agent(...) or person(...)` the approver agent (policy text `approver-policy-2`) answers
`allow`, `deny` with a reason, or `escalate` when it is not sure, the action is irreversible beyond what the goal
states, evidence is missing or the payload asks it something. `allow` approves the stage and no person is asked;
`deny` is a rejection (it drives the rework); `escalate` opens a person approval for the same stage, linked with
`escalated_from` (unique, so a stale worker can never open a second one: a person's rejection is terminal). The
agent is asked once per stage: a restart finds the escalated row and does not ask again. Stages after it stay
mandatory. `agent or person` is refused for contracts that must always have a person (`email.send`). A plain agent
stage keeps `approver-policy-1` and cannot escalate outside a rework block; inside a rework block it is policy-2
too: not sure hands the stage to the person of the next person stage (that stage still asks), and with no person
after it the run ends `rejected` without a repeat (`decision_code` `escalated_without_person`).

The approver agents are pinned at activation (`execution_snapshot.approvers`: agent id and the digest of instructions,
model and tools); readiness is red when one is not ready. Before the gate asks an approver, and again after it answers,
it compares the pin with the current agent. A changed approver holds the stage (`pending`, reactivate) and cancels
the agent approvals it had stored but nobody consumed. Activations made before this change carry no pin and keep
their behavior.

Schema: `workflow_approvals` gained `decision_reason`, `decision_code` (`escalated`, `approver_unavailable`, `escalated_without_person`,
`handed_to_person`) and
`escalated_from`, and the state `escalated`. The TLA+ model is `formal/workflows/WorkflowsRework.tla`.

## Running a service app job (`app.run_job`)

Built for service workflows (TEAG-1344 W12; workflows PRD requests T3 and T4), behind `agent_workflows_engine` and
`data_app_jobs`. Contract `app.run_job`: write, retry `once`, `owner_service`, asynchronous. Input: `app` (the app slug)
and `job` (a job name from the app's `agnes-config/jobs.json`), and optionally `params` (values for the params the job
declares, an object whose values may be references). Output: `job_run_id`, `status` (`succeeded`, `failed`,
`timed_out`, `lost`), `exit_code`, `summary`, `started_at`, `finished_at`. A workflow with this step needs
`budget.minutes` (`time_limit_required`).

- **Params** (TEAG-2430, idea E of workflows v2; design `docs/superpowers/specs/2026-11-21-app-job-params-design.md`).
  The job's `params` in `jobs.json` use the one parameter schema of `src/workflows/param_schema.py`: the shorthand of
  form fields and `output_schema` (`compile_shorthand`, which gained a `date` token) plus a long form
  `{"type": ..., "help": ...}`, compiled to a JSON Schema subset and stored on the job. The step's params are checked
  three times; an undeclared name and a wrong type are errors everywhere (Zdeněk Šrotýř, 21 Nov 2026). At save the
  validator of a service workflow looks the job up (`ValidationContext.resolve_job_params`; never for a person's
  workflow, so a save error does not reveal another app's params) and checks the literal values
  (`job_params_invalid` on `do[...].input.params.<name>`; a reference is checked at run time only); a missing
  required param is only a warning there (`job_param_missing`), so **New service workflow** can save version 1 before the
  params are set. Readiness re-validates the saved definition and adds a red `job_params_invalid` for a missing
  required param, and `job_grants.start_refusal` refuses a person's live run for any of them. Right before the start
  the values are checked again against the job row the start uses, so a redeploy between plan and start cannot pass
  old params to new code; a mismatch fails the step with `job_params_invalid`, a lasting code that pauses an
  service workflow. An explicit `null` for a declared optional param means not given; for an undeclared name it is
  refused. The checked values are part of the plan's payload, so a definition without `params` plans the same
  payload as before. `params` is an optional contract input, which changed the contract's fingerprint; the contract
  lists its previous fingerprint in `earlier_fingerprints` and `ActionContract.pin_matches` accepts it in the drift
  checks (readiness, the authority gate, the walk), because a version saved before cannot contain `params`. Labels and
  help stay in `public()`. The editor's step panel draws one field per param of the picked job (control `job_params`).

- **Before the start.** The job grant and the service account's current rights are checked on every plan and again
  right before the start (`check_job_start`): `not_instance_workflow`, `job_not_granted`, `service_account_changed`,
  `service_account_inactive`; the app must be deployed and running (`app_not_runnable`) and declare the job
  (`job_not_found`). A refused start fails the step with the code and one sentence (`job_grants.refusal_message`,
  called with the app's name, the job and, for `job_not_granted`, the job the workflow is granted instead) that says
  what an admin does about it; it never blocks the run. The run keeps the code in `error_code` (returned by the run
  APIs, shown under **Code for support** in the web), and the admin alert's detail ends with it. A live run started by a person (`POST /api/workflows/{id}/runs`) is refused up front with `409`
  and the same code and sentence when the grant is missing or no longer fits (`job_grants.start_refusal`, the readiness
  rule), so revoking a grant does not leave a started run to fail; a request that repeats an existing run's
  idempotency key still gets that run.
- **Start-or-get by step key.** `workflow_job_links` keys a job run by `(root_run_id, invocation_key)`, so a new run
  gets a new key. The link row and the job run row are inserted in one transaction that also checks the workflow
  fence, the link first: a second start for the same step meets the link and returns the job run it already started.
  The container starts only after the commit. Once a step started a job, planning it again with another `app` or
  `job` fails the step with `job_params_changed`, and the result of a start always names the linked job run. The job's timeout is the smaller of its own and the time left in the run, so
  the reaper stops it at the run's deadline even while the engine is paused or off.
- **Observing.** The step polls the job run every 15 seconds. `succeeded` finishes the step; `failed`, `timed_out`
  and `lost` fail it with `job_failed`, `job_timed_out` or `job_lost`. The link is marked settled then; until then
  the keep-50 cleanup of job runs skips the linked run.
- **After a crash.** Only this action recovers an orphaned attempt instead of recording `outcome_unknown`
  (`RecoverableExecutor` in `src/workflows/engine/recovery.py`): a link and its job run found → the attempt is
  accepted and the step keeps observing that job run; no link → nothing was started (both rows commit together), the
  attempt is rejected and the step fails with `job_lost` (transient for the watcher); a link whose job run is gone → the step fails with
  `job_link_irreconcilable`. A failed lookup is raised and retried on the next tick, never read as "no job". The run's
  deadline is unchanged. `send` never ends unknown: after the commit it answers accepted, before it rejected, and a
  database error before the start blocks the step (`link_lookup_failed`, `start_check_failed`, transient), withdraws
  the attempt and plans it again on the next tick, where the link decides whether the job had started.
- **An unclear runner answer.** A runner that does not answer while starting the container leaves the job run
  `running`; the reaper settles it (present → keeps running, absent after the start grace → `lost`). Before W12 the
  run was marked failed at once, while the container could be up.
- **Stopping.** Cancel and the run's time limit stop the job (`stop_run`). A stop the runner does not confirm keeps
  `stop_unconfirmed` on the step and ends the run with `error_code` `job_stop_unconfirmed`, so the watcher pauses the
  workflow and alerts admins. Until the watcher acts, the unique index of
  running job runs refuses a second start of the same job.
- **In the web (W99).** An admin creates one without the designer and without the CLI: **New workflow** on the
  **Service workflows** tab (**New service workflow** where the tabs are not shown) opens the dialog **New service
  workflow**, shown when the
  per-user guard `agent_workflows_instance_authoring` (`exposure.authoring_on_for(user, instance=True)`) holds. The
  form lists apps from `GET /api/data-apps?view=instance&kind=hosted` bound to an active service account, their jobs
  from `GET /api/data-apps/{slug}/jobs`, builds the one-step definition client-side, then calls `POST /api/workflows`
  with `instance: true` and `PUT /api/workflows/{id}/job-grant`. A grant that fails after the create is reported and
  the page opens on **Settings → Job grant**. `GET /api/workflows/{id}` returns `job_grant` with the app's name, the
  service account's name and who granted it, and `instance_operations` includes `grant_job` for an admin who may grant.
  The **Change job** dialog (also opened by the page note's **Change job**, `?tab=settings&grant=change`) says when
  the active version starts another job than the one picked, and, when the newest saved version starts the picked
  job, offers **Grant and activate version N** (`POST .../activation` with `job_grant`, see *Service workflows*).
  The run console's `job_runs` maps each step run that started a job to the app, the job, the job run's status and
  last line, and `href`, the app's page opened on that run (`/apps/detail/<slug>?job=<job>&job_run=<id>#jobs`); the
  step shows that line and keeps the raw output behind a disclosure.
- **On the app's page.** A job run's `started_by` says who started it in words, and `started_by_workflow` names the
  workflow run (title, run id, link) only for a reader who may open that run (`authorize_run` with deputies, plus
  `exposure.can_see`); anyone else reads `A workflow`. `agnes app jobs runs` and `show` and MCP `data_app_job_runs`
  print the same.
- **Test runs and replays** simulate the step and start nothing.

## Phone calls

Part of `agent_workflows`; also needs `voice_calls`. With `voice_calls` off, `phone.call` is not in the contract
list, the validator answers `unknown_action`, readiness is red (`voice_switched_off`) and no new call is placed.
Calls already placed keep working: Twilio status callbacks, cancellation, the sweep, the result job and cost
settlement do not read the switch, and a step whose call is in flight still observes it to the end.

- Contract `phone.call`: write, retry `once`, `owner_service`, asynchronous. Input: `to` (a `phone` binding, an E.164
  number, never a literal and never taken from a step), `agent` (a `$bindings.<name>` of kind `agent`: who speaks, its
  voice and caller ID; its instructions are not used, only the brief), `questions` (1 to 5 texts of at most 300
  characters), `brief` (at most 2000 characters) and `language` (`cs` or `en`). The output: `call_id`, `outcome`
  (`answered`, `no_answer`, `busy`, `voicemail`, `wrong_person`, `declined`, `failed`, `unknown`), `reason` (only with `declined`: `not_now` or `refused`), `provider_status`, `summary`,
  `quotes` (each `speaker: callee`, `text`, `chunk_id`, `start`, `end`, `label: transcript quote`), `transcript_url`
  (nullable), `duration_s`, `processing_failed` and `placement_uncertain`. The provider status is kept apart from the
  conversational outcome. Everything in the output is untrusted content downstream, like any step output.
- Approval: `requires_person_approval`. The validator refuses a `phone.call` whose approval lacks a stage
  `person($bindings.<person binding>)`, and `agent(...) or person(...)` is not allowed. The approved payload holds the
  resolved number, the agent, the represented owner, the questions, the brief, the language, the exact spoken
  disclosure and the duration and cost limits, so a change to any of them is a different payload. Just before the
  dial the executor plans again, compares the digest, checks authority and requires a consumed `person` approval of
  exactly this payload for this attempt; otherwise it dials nothing.
- Anti-abuse: there is no number list. The protection is the person approval on every call, the `voice_calls` switch, the
  audit trail (`voice.outbound.place`, `.outcome`, `.cancel`, `.quarantine`), a cap on dial attempts per 24 hours
  (`voice.outbound.max_calls_per_day`, default 20, reserved atomically under an advisory lock, counting unanswered
  and uncertain attempts); the same number may be rung again right away. A call held back by the cap blocks the run
  and is retried; a call is never dialled twice.
- Engine: an action contract with `asynchronous` goes through plan, authorize, approve and dispatch as any write. An
  accepted dispatch does not finish the step; the step then waits (`StepWaiting` reason `external`), observes the
  operation on every wake (`kick_run` from the Twilio callbacks and the result job) and on its periodic poll (30
  seconds, the backstop for a lost wake-up), and finishes only when the result is published. A run cancel reaches
  the action's `cancel`, which hangs the call up. The record `voice_outbound_calls` is keyed on the root run and
  invocation key, never on the attempt number, so a retried tick observes the same call.
- The record (`voice_outbound_calls`, Postgres only): intent and the claim to submit are stored before the Twilio
  POST. States: `intent`, `submitting`, `placement_unknown`, `queued`, `ringing`, `in_progress`, `ended`,
  `result_pending`, `done`, `failed`, `cancelled`; a state only moves forward. A lost Twilio response is
  `placement_unknown`: never redialled; a status callback carrying the opaque correlation id (query `oc`) or the media
  stream start binds the call SID. A callback with no correlation, another destination or another SID is refused and
  only its call SID and status reach the audit trail (`voice.outbound.quarantine`). Cancelling during placement is
  stored first and the call is hung up when its SID arrives.
- A `phone.call` is refused inside a `rework` block (validator code `phone_in_rework`): a retired round cannot take
  back a call that is in progress.
- Deadlines: ringing 30 seconds plus a 60 second queue allowance, then the call is hung up and reported as
  `no_answer` (only when nobody answered). A hang-up Twilio does not confirm leaves the call in `stop_pending`; the
  sweep retries it and "ended" is recorded only once the hang-up is confirmed or Twilio reports the call finished. A
  row still `submitting` after 60 seconds with no SID becomes `placement_unknown` (never redialled); an `intent` that
  never reached the submit is closed as `not_placed` after 5 minutes, freeing its slot, and an invocation a lost worker
  left in `outcome_unknown` is settled from the call record by the sweep. Provider data that arrives after the call was
  closed locally (status, duration) is merged into the record without moving its state; the conversation is the smallest of `voice.max_call_minutes`, the time left in the workflow and what the
  workflow budget affords, enforced locally and with Twilio `TimeLimit`; the result has two minutes after the call
  ends, then a degraded result (`processing_failed: true`) is published. The `voice-call-sweep` job covers a missing
  SID, queued, ringing, active, hang-up pending and result pending calls.
- Opening and scope: the callee speaks first. The TwiML submitted with the call is a speech `<Gather>` (3 seconds,
  `actionOnEmptyResult`) whose absolute https action is `/api/voice/twilio/outbound/opening?oc=<correlation>`. Twilio
  signs that request like the status callback; the handler also checks the correlation, the dialled and caller
  numbers, the direction and the account, and quarantines anything else with a hang-up answer. The answer is TwiML
  played by the telephone system itself, so no brief and no model can skip it: "Haló, slyšíte mě?" / "Hello, can you
  hear me?" only when `SpeechResult` is empty, then the approved disclosure, then a second speech `<Gather>` (4
  seconds) whose action is the same route with `stage=answer`. The first words are stored server-side under the
  correlation (same TTL as the stream token), so a Twilio retry of either stage is answered identically. The answer
  stage returns `<Connect><Stream>` with the stream token (stored under the correlation at placement) and the
  parameters `heard` (first words), `answer` (the reply to the check question) and `silent`; each is cleaned
  (control characters removed, angle brackets escaped, 200 characters at most) and stored once as a callee line of the
  transcript, and the model gets one text turn with them as untrusted data: a yes continues with the first question, a
  no or refusal ends the call politely, an empty answer leaves the silence recovery to repeat once. The disclosure says the caller is an AI assistant calling on behalf of the workflow owner (it does not
  mention the written transcript; no audio is recorded), and ends with the check question "Is now a good time for a short
  call?". The approved payload holds that exact text, the effective voice (agent override, else `voice.default_voice`)
  and its grammatical gender; the model instruction receives the stored text, never a re-rendering. Czech wording
  follows the gender in `src/voice/gender.py` (female "asistentka", male "asistent", any other voice "systém"); the
  `<Say>` voice stays `Google.cs-CZ-Wavenet-B` because Twilio has no male Czech voice, unless the admin key
  `voice.say_voice_follow_agent` is `true` (default `false`, read on every call): the opening lines then use
  `Google.<locale>-Chirp3-HD-<Persona>` for the pinned voice when it is one of the 30 Chirp 3 HD personas listed in
  `src/voice/twilio.py` and the call language is one of the locales Twilio supports for Chirp 3 HD (`CHIRP3_HD_LOCALES`;
  Czech is not one, so Czech calls always keep `Google.cs-CZ-Wavenet-B`), without `<prosody>`; any other voice or language keeps
  the fixed phone voice. The hello `<Gather>`
  ends on a fixed 1 second of speech silence (`speechTimeout="1"`), the answer `<Gather>` stays on `auto`. With `voice.transcription_language_hint` on (default `false`; it applies to every voice call, inbound included), Czech and
  English calls send `inputAudioTranscription.languageCodes` (`cs-CZ`, `en-US`) in the Gemini setup. After the first
  question has been asked, an agent turn that is a short goodbye with no question hangs up the call once its audio has
  played and 2.5 seconds have passed without the callee speaking (`ended` / `agent_hangup`). The owner and agent names, the
  voice, and the duration and cost limits are pinned at the first plan of the step so a rename or a config change
  while the approval is pending does not change the approved payload. The model gets no generation-triggering opening
  turn: it listens. If nobody answers the check question, the session says one short repeat after about 6 seconds
  and a goodbye after about 8 more, then ends the call (`ended` / `silence`). A payload without a pinned voice (an
  approval made before this behaviour) keeps the earlier flow: the disclosure ends with "I have a few questions for
  you" and the model starts with the first question.
  A person who says it is not a good time or refuses gets the outcome `declined` (reason `not_now` or `refused`; the summary is a fixed line in the call's language),
  a completed attempt: no redial, no invented answers. Silence or a hang-up alone is never `declined`.
  The system instruction forbids payments, codes, PINs, transaction authorisation, binding commitments and
  substantive voicemail messages. The brief and questions are delimited data.
- A call that finished but left no callee speech in the transcript is `unknown` with `processing_failed`, never
  `no_answer`. Status callbacks of an outbound call are accepted only through the correlation id in their URL; one
  without it, or with another destination or SID, is refused and nothing is finalised.
- Result: one worker job (`workflow-phone-call-result`) per call reads the transcript, asks the extraction model for
  the outcome, summary and quotes, and keeps a quote only when it is a verbatim substring of one callee chunk
  (chunk id and offsets kept). It publishes once and wakes the run. The call's transcript still becomes a chat session
  of the owner through the normal voice path.
- Budget: before the dial the step reserves (kind `phone_call`) a telephony allowance
  (`voice.outbound.telephony_usd_per_minute`), a bounded Gemini estimate and a result allowance. After the call the
  components (Gemini, Twilio with its currency, the result model) are settled once when all are final; an unknown
  result-model cost keeps the reservation unknown like the others. A missing
  Twilio price or Gemini usage leaves the reservation `unknown`, also after a cancel, and it is never released as
  zero; 24 hours after the call ends an estimate is settled.
- Disclosure: `phone` is a destination kind. A source that can reach a call needs an acknowledged pair, as for email
  (`linear_project` and, with their switches, `email_reply` and the data sources to `phone`).
- Readiness: both switches, the Twilio and Gemini secrets, an extraction model, the instance's public URL (it must be https, so status callbacks and the call stream are encrypted; a call is refused otherwise), the owner's
  right to run the agent, voice turned on for the agent and a caller ID (the agent's own number or
  `voice.enrolment_from_number`), and a daily cap above zero.
- Not covered here: the live transcript (the `place_call` chat tool and its approval card) is a separate follow-up.
  The organisation deploying Agnes decides its recording and retention policy; Twilio and Gemini are third-party
  processors that its data-protection officer assesses.

## Email in a person's name

Part of `agent_workflows`. `email.send` needs the instance's mail relay, and `email.find_replies` the reply mailbox
below; readiness is red while either is missing. A workflow that only sends needs no reply mailbox.

- Transport (`src/workflows/mail_send.py`): the instance's SMTP relay (`SMTP_HOST` and friends, the operator
  configuration that already serves sign-in links). It is a separate sender from `send_smtp_email`, which is
  untouched. Headers are built with `email.headerregistry.Address`; `From:` is "<sender name> via <instance>"
  (sanitised, 80 characters) on the instance's own address, `Reply-To:` the sender's account email, `Message-ID`
  `<wf-{sha256(root run, invocation key)[:32]}@domain>` (derived at planning, part of the approved payload, kept in the output of accepted and unknown results). The session
  is driven command by command: `mail`, `rcpt` for every recipient (any refusal means `rset` and rejected),
  an authority and switch recheck (a change aborts with `rset` and the step is blocked, the attempt is withdrawn),
  `DATA`, body, final reply (exactly 250 is accepted). A relay that cannot be reached or answers 4xx to `MAIL` or `DATA` before the body is `not_sent` (a refused login is rejected) (tried again, see *Not sent* under [The engine](#the-engine)), a 5xx there is rejected; a final 4xx or 5xx is rejected; a final 2xx is
  accepted even if `QUIT` fails; a dropped connection or timeout after the body is `unknown`.
- Contract `email.send`: write, retry `once`, `owner_service`; destinations `to[]` (1 to 5) and `cc[]` (0 to 5),
  canonicalised (lower case, sorted); the whole recipient set is compared at planning, authorisation, claim and
  send. `requires_person_approval`: the validator refuses a send whose approval lacks
  `person($bindings.sender_person)`. The approval binds the payload hash (sender, reply-to, display name, to, cc,
  subject, body).
- Sender consent (`src/workflows/sender_identity.py`): a `workflow_consents` row with connection `agnes-mail`
  and a scope of kind `sender_identity` holding the exact recipients, the contract fingerprint and the
  disclosure digest (the resolved sources of every pair whose destination is an email). Required when the sender
  is not the owner; activation pins it (`pins.sender_identity`), `authorize_operation` and `claim_check` re-derive
  the requirement from the pinned definition and refuse on any difference, a revoked or expired consent or an
  inactive sender. No migration: the existing consent table already stores a free scope.
- `email.find_replies`: read, `owner_service`, takes `send: $<send_step>.output` only. The validator accepts a
  direct reference to an earlier `email.send` step and nothing else. At run time the engine's own records of the
  same run (and branch and iteration) are consulted: the step must have succeeded, the rendered object must equal
  its recorded output, and the step must carry the durable send record described below, so a copied, edited,
  other-run or seeded object is refused. A send whose outcome is unknown is not readable until a person
  reconciles it to accepted. In a test run a simulated send returns an empty, complete result and never opens a
  connection; a seeded test run never reads live mail. Only a send of the same run can be read: a later
  scheduled run cannot read an earlier run's send, so wait inside the run (a person step) before reading. A rerun of
  a failed run reads the send it took over, whose step carries the failed run's send record.
- Reply routing (`src/workflows/reply_mailbox.py`): `Reply-To` lists the sender and a per-email reply address from
  `workflows.email_reply_address_template`. A template that is set but has no `{token}` or forms an address the
  mailbox search cannot use (anything outside letters, digits and `._%+-@`) makes the send refuse and readiness
  red. An unset template is red only for a workflow that reads replies with `email.find_replies`; a workflow that
  only sends gets an OK readiness item (`replies_not_received`) and its emails go out with `Reply-To` listing the
  sender alone, an empty reply address and mailbox in the payload and the send record, and no footer line about
  replies, so a reply reaches the sender and Agnes never receives it. The executor reads the pinned definition to
  decide, so a workflow that reads replies still refuses to send without a template. The token is 20 base32
  characters, an HMAC of the server signing secret over the root run and the invocation key, so planning again,
  a restart or another worker gives the same token and a new invocation a new one. It is part of the approved
  payload, so the approval covers both Reply-To addresses. Rotating the signing secret changes the token a later
  plan would derive: replies to emails sent before the rotation stay readable (the address is stored with the
  send record), but an approval that was still pending at the rotation has to be approved again. An email with a
  reply address carries a footer saying replies are also received by Agnes; the sender consent covers the reply
  domain (empty when there is no reply address), and the digest the sender confirms includes it, so a consent
  given for one domain cannot be submitted for another, and setting the template later asks the sender to agree
  again.
- Durable send record: before the relay is contacted, the executor writes `{message_id, reply_address, mailbox,
  recipients, send_started_at}` into the step run's decision (`send_record`); if that write fails nothing is
  sent. The mailbox identity comes from the approved payload, `send_started_at` is taken immediately before the
  connection. The engine keeps `send_record` when a step is finished, including a recovery after a crash between
  SMTP accept and the saved result, so a send reconciled to accepted still has its replies read, and a rerun that
  takes the step over copies it. No new table.
- Reading: the vault secret `workflows/reply_mailbox` (host, port, username, password, folder; set with
  `agnes workflow reply-mailbox set|check|clear` or `PUT /api/admin/workflows/reply-mailbox`) is used over TLS
  with certificate verification. The folder is opened read-only (`EXAMINE`), the search is `OR (OR TO CC) HEADER
  Delivered-To` for the reply address since one day before the send, and messages are fetched with `BODY.PEEK`
  only: flags are never set and nothing is deleted. The mailbox identity (username and host) at read time must
  equal the one recorded with the send. The SMTP relay connection verifies its certificate too.
- Acceptance: a message is a reply only if it is addressed to the reply address (To, Cc, Delivered-To or
  X-Original-To), arrived no earlier than five minutes before the send, names our Message-ID in `In-Reply-To` or
  `References` (message ids are parsed per RFC 5322, comments ignored), comes from exactly one address that was a
  recipient, is not automatic (`Auto-Submitted` other than `no`, `Precedence` bulk, auto_reply or junk,
  mailer-daemon or postmaster, `multipart/report`), has headers within 64 KB (a larger block is excluded, never
  judged by a prefix) and the topmost `Authentication-Results` whose authserv-id equals
  `workflows.email_trusted_authserv_id` reports `dmarc=pass` as a structured result (quoted reasons and comments
  are ignored; every `dmarc` result in that header must be `pass`). With that setting empty no reply is accepted.
  Everything else is counted by reason in `excluded`.
- Text: `BODYSTRUCTURE` is fetched and the first non-attachment `text/plain` part of the top-level message is
  fetched alone by section number with a byte cap (never inside an attached `message/rfc822`); transfer encoding
  and charset are decoded; `truncated` is true when the part is larger than the cap and `html_only` when only
  HTML exists. A structure with more than 50 parts or deeper than 8 levels yields no text and `truncated`.
- Output: `replies` (`from`, `received_at`, `subject`, `text`, `truncated`, `html_only`, `uid`, `source`, the
  last being `email_reply:<address>`), `excluded`, `complete`, `has_more`. At most 200 newest candidates are
  scanned, 10 replies and 64 KB of text are returned, at most 8 KB per reply, and each network operation times
  out after 20 seconds with a 25 second budget between messages; hitting any cap sets `has_more` and `complete:
  false`, so an empty result is only authoritative when `complete` is true. "No replies yet" is a successful empty
  result; there is no wait primitive in this slice.
- Readiness for a workflow with `email.find_replies`: the template is set and contains `{token}`, the trusted
  authserv-id is set, the vault secret is set, and (when probing) the login and a read-only open of the folder
  succeed. Plus-address delivery to the mailbox cannot be probed and is a manual check.
- Limits to state plainly: `Reply-To` with two addresses is best effort (a client may drop either one); a
  forwarded email exposes the token, so the token is not proof of who answered; DMARC authenticates the sender's
  domain, not the person. Agnes never deletes from the mailbox; retention is the operator's, and reply text in run
  outputs follows run output retention.

## Event start (Jira)

`trigger: {event: {jira: issue_created, site: "acme.atlassian.net", project: SUP}}` starts a live run when a Jira Cloud
issue is created in that project. The site is a literal `*.atlassian.net` host and the project a literal key; neither is
a binding, and the trigger needs only `agent_workflows` (it does not depend on the Jira actions switch).

- *Transport.* It reuses the signed webhook trigger: the owner arms it (`PUT /api/workflows/{id}/webhook-trigger` with
  `provider: jira`, or **Settings** > **Start when a Jira issue is created**, from a signed-in session) and gets a fire
  URL and a secret, shown once. A `webhook: true` workflow is armed with agnes, github or linear only, and an event
  workflow with jira only.
- *Jira setup.* In Jira: System > WebHooks > Create a WebHook, the fire URL as the URL, the secret as the Secret, the
  event Issue created, the JQL `project = KEY`.
- *Verification.* `src/workflows/jira_events.py` checks `X-Hub-Signature: sha256=<hex HMAC-SHA256(secret, raw body)>`
  in constant time over the raw body before the JSON is parsed. `src/agent_triggers.py` is not involved. The payload
  `timestamp` must be an integer of epoch milliseconds within 24 hours in the past and 5 minutes in the future, else
  `401 stale_timestamp`.
- *Admission, under the workflow lock.* The verified facts (event, site host of `issue.self`, project key, issue id)
  are matched against the definition of the active activation read under the lock: another event type, another site
  or another project is recorded as `ignored` without a dedupe key, so it never uses up the issue's identity. A paused
  workflow, a missing active version or a definition that no longer declares the event is `ignored` as well: an event
  that arrives while the workflow is paused is dropped, and Jira does not retry a `202`.
- *Dedupe.* The identity is `jira:<site>:<issue id>`, kept for the whole workflow across activations: it is looked up
  in the accepted deliveries and in every root webhook run of the workflow, so a resent delivery, or a retry after
  the workflow was activated again, answers `duplicate` with the first run. The run has `trigger_kind: webhook` and
  that identity as its key, so run responses add `started_from: "jira"` and the run reads "Started by: Jira".
- *Limits.* The hourly cap is unchanged. The open-run cap counts live root runs only (webhook triggers of every
  provider), so an open test run or a nested run no longer blocks deliveries.
- *Input.* `$run.input` is a projection, not the raw body: `source`, `event`, `site`, `issue_id`, `issue_key`,
  `project_key`, `issue_type`, `summary`, `description` (plain text from the Atlassian document or string, up to 8 KB,
  cut with a marker), `reporter`, `created` and `url`. It is untrusted content like any `$run.input`.
- The run kind stays `webhook`; nobody is its initiator and the owner's rights apply.

## Engine only (`agent_workflows_engine`)

Two switches decide whether workflows work and whether people see them:

| `agent_workflows` | `agent_workflows_engine` | Mode |
|---|---|---|
| off | off | off: nothing runs; cancellation and cleanup of runs keep going |
| off | on | engine only |
| on | either | full: works and is visible, as before the split |

Engine only runs everything the engine does in full mode: schedules, the
coordinator, actions, authority checks, approval and task expiry, the watcher,
telemetry, run events and the signed webhook trigger
(`POST /api/v1/workflow-triggers/{id}/fire`). What people see:

| Surface | Non-admin | Admin |
|---|---|---|
| `GET /api/workflows` | `404 feature_disabled` | Service Workflows only |
| Routes under `/api/workflows/{id}` gated today | `404` | a Service Workflow only; any other `404` |
| Create, `dsl`, `validate` with `instance: true` | `404` | allowed (a Service Workflow) |
| Create, `dsl`, `validate` without it, `bpmn-drafts`, `/api/workflow-tasks*`, `/api/workflow-approvals*`, the reply mailbox | `404` | `404` |
| `agnes workflow` | follows REST | follows REST |
| `workflow_*` MCP tools that author or start runs | hidden | hidden |
| `/workflows`, `/workflows/{id}` pages and the menu entry | not found, hidden | shown |
| `/workflow-tasks/{id}`, `/workflow-approvals/{id}` pages | not found | not found |
| Designer, its skill, the workflow user docs | off | off |

Unchanged in every mode, because they are how a person stops something: pause,
deactivate and withdraw a consent, run cancel and reconcile, run reads
(`GET /api/workflows/{id}/runs`, `GET /api/workflow-runs/{id}`), the settle page
and the run-view MCP tools, all by artifact access. A workflow is still an
Artifact, so artifact lists, search and inbox notices follow artifact access.

A Service Workflow is one whose owner is the Agnes system identity
(`agnes@system.local`, a system user; see [Service workflows](#service-workflows)).
Engine only does not stop people's own active
workflows: turning `agent_workflows` off on an instance with workflows keeps
them running, with their owners able only to pause them and read runs. Pause
them first if they should stop. Approvals and tasks of such workflows wait
until they expire, since their routes answer `404`.

## Service workflows

Decided by the workflows owner as request T1 (TEAG-411; amends D3 for service
workflows only), built behind `agent_workflows_engine`. On 21 Nov 2026 (TEAG-2416)
the owner amended TEAG-1344 decision Q114: an admin with a full-surface credential
creates, grants, operates and runs a service workflow through MCP exactly as
through the CLI (`workflow_dsl`, `workflow_validate` and `workflow_create` take
`instance`; `workflow_grant_job` and `workflow_revoke_job`), and a caller without
one, an agent included, still does nothing with service workflows. The MCP tools
call the same REST routes with the caller's own credential, so the routes'
gates decide: an OAuth connector token and a chat token are `stack`-surface and
are refused, a full-surface personal access token is accepted. With only
`agent_workflows_engine` on, `tools/list` keeps hiding the workflow MCP tools,
as that switch and the matrix above say; an admin there uses the CLI, or calls
a tool by name (a hidden tool stays callable and keeps its route's gate). A Service Workflow
keeps the instance working, such as a sync a service app runs every few
minutes.

- **Execution identity.** It is owned by and runs as `agnes@system.local`
  (kind `system`, never a person, no sign-in, no token). The identity is
  created on the first `POST /api/workflows` with `instance: true`.
- **Its only authority.** It may start the one service app job its Job Grant
  names (`app.run_job`); the job runs with its service account's rights when
  it starts. The validator refuses, on create, version save, restore and at
  activation, any other step (agent, human, nested workflow, `by`, control
  steps, another action), a trigger other than a schedule or a plain manual
  start, any binding, consents, `watch` and an approval other than `none`
  (`instance_definition_refused`). The authority check refuses any other
  action at run time (`instance_action_refused`).
- **Who operates it.** An admin acting as a person (own session or personal
  token, not an agent, a chat credential or a system account, with the full
  `all` credential surface, and with reach to private content in super admin
  mode) may activate, deactivate, pause,
  resume, start or test-run it, cancel its runs, settle an action whose result is unknown and save versions. The role is
  `instance_admin` (`src/workflows/operators.py`, decided once in
  `resolve_operator`); the database re-checks under the workflow lock that the
  owner is the Agnes identity and the actor is still an admin. Pause and
  deactivate work also with the switch off; the rest need it on, and the
  schedules of Service Workflows are skipped while it is off. An admin whose
  credential is narrower is told why with `403 not_eligible` and a `reason`
  (`exposure.instance_admin_refusal`) instead of "only an admin": on dsl,
  validate and create for both `stack_surface_credential` (a `stack` personal
  access token) and `super_admin_required` (no reach in super admin mode); on a
  route that names a service workflow, and in the list's `note`, only for
  `stack_surface_credential`, since that admin can give themself a full-surface
  token, while super admin mode keeps answering `404` like any other private
  content. Anyone else still gets `404`. `validate` with `instance: true` warns with
  `budget_cap_missing` when `budget.usd` is missing and a step can spend money, since readiness refuses it then.
- **Records.** Runs carry `owner_user_id` = Agnes; the activation carries
  `activated_by` = the admin who activated it; audit entries carry the admin
  as the actor and `by: instance_admin`. Nothing reads whether `activated_by`
  is still active, so the workflow keeps running when that admin leaves.
- **Job Grant.** `PUT /api/workflows/{id}/job-grant {app, job}` and `DELETE`
  (admins with a full-surface credential; `agnes workflow grant-job` / `revoke-job`,
  MCP `workflow_grant_job` / `workflow_revoke_job`; audit
  `workflow.job_grant`, `workflow.job_revoke`), one per workflow, stored in
  `workflow_job_grants` with the service account the app was bound to.
  `src/workflows/job_grants.py` `check_job_start(artifact_id, app_id, job)`
  answers `not_instance_workflow`, `job_not_granted`, `job_has_schedule`
  (the job still has its own schedule in `jobs.json`, so it would also start
  on its own), `service_account_changed` (the app is now bound to another
  account or to none) or `service_account_inactive`; the action reads it
  before each start, so revoking the grant or deactivating the account stops
  new runs. A job whose schedule is not `manual` cannot be granted. Changing
  the grant to another job leaves the active version without its job, so
  `POST /api/workflows/{id}/activation` takes `job_grant {app, job}` (admins;
  `agnes workflow activate --grant-job APP/JOB`, MCP `workflow_activate` with
  `grant_app` and `grant_job`): `job_grants.prepare_grant` checks it like the
  grant route, readiness checks the version against it (`readiness(...,
  job_grant=...)`), and `job_grants.write_grant_in` writes it in the
  activation's own transaction, under the workflow lock. Either both land or
  neither; audit `workflow.job_grant` carries `with_activation`. Readiness
  runs the same check (the grant exists, every `app.run_job` step names the
  granted app and job, the app is deployed and running (`app_not_runnable`),
  the app still declares the job, it has no schedule of its own, the service
  account is the granted one and active), so activation refuses what the first
  run would fail on. A test run simulates the step, so a stopped app does not
  refuse it (a version test tolerates `app_not_runnable` too). Saving warns
  (`job_not_found`) when no deployed app declares the named job. A person's workflow cannot declare
  `app.run_job` (`app_job_instance_only`).
- **Refused.** Handing a Service Workflow to anyone, or any workflow to
  Agnes or to a non-person, through the workflow handover, the admin
  ownership transfer or the bulk reassign (`instance_workflow_owner_fixed`,
  `workflow_owner_not_person`); deputies and consents (owner-only, and nobody
  signs in as Agnes).
- **Alerts.** The watcher sends nothing to Agnes; admin alerts come from the
  service problem feed (TEAG-1344 slice W19).

## Not built yet

The history of decided approvals on the Approvals tab. The Runs tab lists runs and opens one with its steps, attempts, receipts and paths report; it starts test runs and cancels open runs. They land one release at a time behind the
same switch.

## Authority: readiness, activation, consents, deputies, handover

| Surface | What it does |
|---|---|
| `GET /api/workflows/{id}/readiness`, `agnes workflow readiness`, `workflow_readiness` | The readiness check (owner, deputies; an agent only inside its intersection and without live probes) |
| `POST .../activation`, `agnes workflow activate`, `workflow_activate` | Activates a version (the owner, as a person with their own session or token; never a chat or agent credential) |
| `DELETE .../activation`, `POST .../pause`, `POST .../resume` | Retire the activation; pause; resume (owner, or a deputy for pauses the owner or a failure limit set) |
| `GET`/`POST .../consents`, `DELETE .../consents/{id}` | List, lend your own connection, withdraw |
| `POST .../consent-asks` | The owner asks everyone whose consent or lent agent the version misses |
| `GET .../deputies`, `PUT`/`DELETE .../deputies/{user}` | Name a deputy until an end date, end the grant, read what deputies did |
| `POST .../handover` | The owner hands the workflow to another person |

Deactivating, pausing and withdrawing a consent only reduce authority and keep working while the switch is off; everything else answers `404 feature_disabled`.

**Readiness check.** No model is called. Local checks: the definition validates again and still has its digest, it has at least one step (`no_steps` otherwise), no action contract drifted, the owner is active and the workflow not paused, `budget.usd` is set when a step can spend money (an agent step, an agent approver, `phone.call` or a nested workflow, `definition_view.spending_steps`; `budget_cap_missing` names the steps, and a workflow with none of them needs no cap) and every agent step's bound fits it (a step without its own `budget.usd` is bounded at 5 USD, so a lower workflow cap is red; `budget_redo_unfundable` is red when a rework block's rewrite can never be paid for: the rewrite of the block's first agent step (the first one before an approval-bearing step) needs that step's whole bound free on top of what the run has already spent, the first round has always spent something, so the rewrite cannot start when `budget.usd` is not above that bound; it proves the rewrite impossible, not the loop affordable, an agent that cannot be resolved skips the block, and the bound comes from `step_reservation_bound`, the same function the executor uses, resolved through the step snapshot so borrowed agents are included), bindings resolve (people exist, artifacts are changeable, connections available), agents exist and are ready, step profiles can be enforced (an agent step while the chat provider is not `docker` (`provider_cannot_confine`), an apps-runner sidecar that does not answer or cannot create a step's own network (`step_network_unavailable`), or an unmapped sandbox template are red), every consent the definition asks for is given and covers the operations, outputs and destinations, nested workflows are active at their pinned digest and ready, and every disclosure pair is either acknowledged by the owner or, if unsupported, blocked. A connection a consenter lends is not required of the owner, except for an agent step that reads from it, with a named read contract in `tools:` or with `$bindings.<connection>.<tool>`: an agent step always reads with the owner's own login, so readiness checks the owner's access to that connection (a `connection_*` check at `do.<step>.tools`), and `consent_operation_uncovered` counts only the operations of call steps. Live checks: one per connection with an 8 second timeout, four at a time, twelve connections and 20 seconds in all; a healthy observation under 15 minutes old of a shared source is reused, a per-user source is always probed. A probe that did not answer is `unknown` and, like `red`, blocks activation. A check may also be `warning`: it is listed with the checks that need a look, but it does not block activation and is counted neither in `ready` nor in `blocking_count`. Today the only one is `escalation_unresolved` (path `do.<step>.escalate`): a `human` step's `escalate` has nobody to go to today, resolved the same way as at run time; a binding named only in `escalate.to` is checked there instead of as a blocking `binding_person` or `role_unresolved`, and a step that asks `$run.starter` and escalates to `manager` is not checked, because the first person is only known in the run. An escalation that resolves is an `ok` check `escalation` naming the second person. The duration is logged and returned. The report carries `fix_url` on every check next to `fix_link` (REST, MCP and the CLI): the link made absolute with the instance's public address (`PUBLIC_URL` or `server.public_url`; http or https origin only, else empty), built after the caller's permission projection so a hidden link has no `fix_url`; `fix_in_definition`, true when the fix shown to the caller is a change to the definition (the designer in the web app, `agnes workflow edit-preview` and `update --ops` in a terminal, `workflow_edit_preview` and `workflow_update` over MCP); and `readiness_state` (computed before the deputy view hides detail, and present in the `422 not_ready` payload of an activation): `needs_attention` when any check other than a disclosure to confirm is red or unknown or the digest is missing; else `active_ok` when the checked version is the active one (same activation, version and digest), the owner and authority epoch are current, the active activation's connected-tool pins equal the ones the check computed now, and every required disclosure is among the active activation's recorded acknowledgements; else `ready_to_activate`. `ready` is unchanged and still means that activating now needs no new acknowledgement; the CLI headline follows `readiness_state` but exit code 1 still follows `ready`.

**Disclosure.** An acknowledgement id (`pair_id`) hashes the resolved source and destination values (project, channel), so changing either invalidates the owner's earlier acknowledgement.

**Activation.** Owner only. The epoch and the current activation are read before the checks and compared when the activation is written, so a consent granted or withdrawn, a handover or another activation in between fails the call with `409`. The record pins action contract fingerprints, agent ids, consents and nested activations, and a snapshot per agent step (agent configuration digest and composed profile).

**Activation note, changes and returning to an earlier version.** Activation takes an optional `note` (normalized, at most 500 characters, written in the same insert as the activation; audit `workflow.activate` carries only `note_chars`). Readiness returns `current_activation_id` and `changes`, computed from the same active row: the steps added, removed or changed against the active version (`src/workflows/changes.py`; child collections are compared by step identity so only a step's own body counts, and `other` lists changed top-level keys, with `do` meaning the root order differs). `expected_active_activation_id` (omitted: no check; `null`: expects nothing active) is compared with the post-time readiness before any lent agent is copied; a mismatch is `409 active_changed`, and the transactional check stays as it was. Returning to an earlier version is activating it. Newer versions stay saved; runs still in progress on the superseded activation stop (refused as replaced) and what already happened is not undone; an armed webhook trigger keeps calling and starts the restored version, an unarmed one stays unarmed; a schedule restarts from the new activation's time; lent agents are copied from the lender's current configuration, not from the old snapshot; a nested workflow's active digest must still match its pin or readiness is red; a contract that changed since the version was saved shows as the existing red reason. A version that needs a new sender consent for email in a person's name cannot be returned to directly, because that consent can only be given for the latest or active version: save the definition again as a new version, then the person consents to it.

**`authorize_operation`** is called right before each claim. It binds one credential subject (the owner, or the consenter when the activation pins a consent for that connection) and intersects that subject's current rights, the consent scope, the activation and the agent limits. The caller cannot choose the operation or connection: they come from the contract, and the step must declare the contract (an agent step only its read tools). `claim_attempt` always runs the same check again inside its transaction, derived from the locked invocation's stored subject, consent and contract: the subject's account, the consent's liveness (`clock_timestamp()`), that a consent pinned for the connection is the one carried, and the subject's current access to the connection (enabled, granted, connected). The permitted subject comes from the activation (the owner, or the consenter pinned for that connection) and the invocation must carry exactly that subject; the connection checked is the one pinned by id at activation, not a lookup by name. An invocation planned without a subject cannot be claimed unless its contract uses the owner's service, and the service contracts re-check their own authority at the claim (the owner's manage level on every artifact an `artifact.update` step can target; every pinned agent still ready, unpaused and unedited). Group-grant visibility and the connection's state are re-read inside the claim transaction; the artifact level check runs just before it opens, so it is not atomic with it. The executor builds the `Operation` with `step` the step name (steps inside `do`, `switch`, `fork` and `for` are found by name), `resources` only the destination values and `outputs` a field to values map.

**Consents.** Granted by the person for their own connection, only for what the definition asks; a narrower scope is accepted. A lent connection serves the call steps whose operations the consent covers, named contracts and `tool.read`/`tool.write` alike, with the lender's credentials and tool grants; an agent step never uses it, whether it reads with a named read contract or with `$bindings.<connection>.<tool>`, and reads with the owner's own sign-in, so a consent never needs to cover an agent step's read. Granting and withdrawing move the authority epoch, so an active workflow has to be activated again; withdrawing pauses it, and a run started while the workflow is paused is refused with `409 workflow_paused` and a sentence that names the pause reason and what to do (`src/workflows/errors.py` `paused_message`; the pause is checked before the epoch).

**Asking a lender.** Reading readiness never notifies anyone, because a deputy or an agent reads it too and a read must not send in the owner's name. The owner asks with `POST …/consent-asks` (**Ask lenders** on the Versions tab, `agnes workflow consent ask`, MCP `workflow_consent_ask`; owner only, a person), and a refused activation asks as before. When that local check finds `agent_loan_missing`, `consent_missing`, `consent_resources` or `consent_outputs`, `consents.ask_lenders` maps the red check's path (`bindings.<name>` or `consents[<i>]`) back to the requirement and sends that person one `workflow_consent_request` inbox item (a needs-you kind). Its event key hashes the authority epoch, the person, the connection and the operations, so it is sent once per missing consent and again only after the epoch moves. It links to `/workflow-consents/<id>`, served by `GET /api/workflows/{id}/consent-request`: the workflow's title and owner and, for the caller only, each agent or connection the definition (latest or active version) asks them for, the steps that use it, the operations, the disclosure sentence and their live consent, with no other part of the definition. A grant that leaves nothing asked of that person unlent resolves the item. The `agnes-mail` sender consent is not offered there; it still needs the digest, fingerprint and version from readiness. Readiness names the page in the fix text of the four codes.

**Other people's agents.** An agent binding may carry an `owner` (a person binding). The workflow owner borrows the agent: the agent runs as a copy that belongs to the workflow's owner, so there is one execution model for owned and borrowed agents.

- *Lending is a consent.* The agent's owner grants it through the ordinary consent route with `connection: agent:<slug>` and operations `approve:<step name>` (the agent may approve that step) or `run:<step name>` (the agent may run that step). The row is a `workflow_consents` row with `scope.kind = agent_loan`, `scope.agent_id`, `discloses_instructions: true` and the disclosure sentence "The resolved instructions of this agent are copied into runs of this workflow." There is no new table, column or digest: the consent does not bind to the agent's current text.
- *Activation makes the copy.* Readiness resolves the lender's agent as the lender (ready, not paused, the lender active, the consent live and covering every step that uses it) and builds an execution spec: the resolved instruction text, the model and provider, the action policy and the execution profile. If the agent's instructions come from an artifact, the lender must be allowed to hand it out (Editor level), not only to read it. The spec digest is pinned in the activation (`pins.borrowed_agents`: source agent, lender, consent, spec digest, copy id and slug). Activation creates an ordinary agent that belongs to the workflow's owner from the spec (`bw-...`), with no lender credentials, memory, sessions or webhooks, and the step snapshot points at it (`agent_id`, `exec_slug`, `borrowed`). The source agent is provenance only; the lender gets a notice.
- *Runs belong to the borrower.* Step runs, approver runs, sessions, jobs, webhook events and the broker's per-agent budget all use the copy's id, so none of them is reachable through the source agent id: the lender, the lender's agent token and the lender's webhooks never see them. Spend is reserved on the workflow's root budget as for any agent.
- *Permissions.* Effective permissions are the spec's restrictions, intersected with the step's, with the borrower's current rights and with the instance restrictions. An approver stays tool-less and advisory, and an approval of `email.send` still needs the sender's own person stage.
- *Stop conditions.* At every admission (approver evaluation, step launch and queued launch, broker requests of a running step, the action claim) Agnes checks that the switch is on, the consent is not revoked and not expired (`expires_at > clock_timestamp()`) and the lender's account is active. An admitted external operation can still finish. Editing the lender's agent afterwards changes nothing for an activated workflow; reactivation adopts the new text.

**Deputies.** Owner-managed, end date required (at most 366 days). A deputy may view, pause, resume, rerun a failed run, resolve an unknown outcome and answer approvals routed to the owner. Each operation is stored with the deputy's identity in the same transaction as the change and the owner is notified (`owner_notified_at` is set only when delivery worked). The deputy grant and the owner are re-checked under the workflow lock.

**Handover.** In one transaction: ownership moves, the workflow is paused, the epoch moves, pending approvals are cancelled, consents that do not allow succession lapse and deputies are removed. Root-run locks are taken after the workflow lock and before the workflow row is updated, so a concurrent claim cannot deadlock with it.

## The web pages

`/workflows` lists the workflows the signed-in person can open (name, owner, state, saved version) and `/workflows/{id}` is one workflow, in tabs. Diagram draws the saved definition from the definition alone with React Flow, laid out by elkjs (loaded only when the tab opens): a card per step, a decision pill with labelled branches, an approval as a note on its action card (`FlowNodeSpec.note`, "Approved by: …", whose click opens the step at Approval through `noteTarget`, an `info`-only id with `gate: true`; a waiting, refused or stopped approval marks that card), a group for each fork and loop, and a plain sentence per step in a list below it that a click on a card scrolls to; the renderer takes a status per step for a run overlay. Readiness shows the readiness check with a reason for every item and a button that asks the connections. Definition shows a version's YAML, the version list and a line comparison of two versions. Settings holds the owner's activation controls, the consents (the person a workflow asks lends it there), deputies with a required end date and the handover. In a run's diagram the side panel of a call step and every approval (the Approvals tab and `/workflow-approvals/{id}`) list "Where the values come from" for each input field, in plain words (see [Call actions and approvals](#call-actions-and-approvals)); an approval whose origins could not be determined says "Not available. Check what is sent above before approving." and can still be decided. The pages only call the `/api/workflows` routes above; the left-menu entry and both pages exist only while `agent_workflows` is on (the pages answer `404` otherwise).

### Editing in the diagram

The Diagram tab is the editor; there is no separate edit mode. A click on any card, the start card included, opens its panel. The panel is a `modeless` `SidePanel` that slides over the right of the diagram (D37), from the canvas's top (`--pane-top`, set by the editor on the pane host, which clips rather than scrolls) to its bottom, so its header stays put and only its body scrolls. Its ⋯ (`bar.menu`) has **Replace step…** (the "+" kind menu; a pick applies `delete` and `insert` at the same slot as one undo unit, then the usual follow-ups) and **Delete step**. A step's action (`call`) is a read-only label once set. An `approval_person_required` issue on the step adds **Ask <person> to approve** under Approval (`approvalFixValue`: the contract's `sender_binding`, or the workflow's only person binding), applied as one `set` of `approval`. The diagram keeps its full width and zoom: it pans the selected card clear of the panel (`coveredRight`), whenever the selection or the covered width changes. Another card switches the panel, and a click on the empty canvas closes it, as do ✕ and Escape. Closing never asks, because the edits live in the working copy. The designer is docked at the bottom of the page across the diagram's column, `min(448px, max(45dvh, calc(100dvh - 280px)))` tall: the chat fits in a window of about 730 pixels or more, and a shorter window keeps 280 pixels for the page, or at least 55 % of its height; the designer's chat drops the standalone chat's 384-pixel minimum (`useViewportRest(0)` when it proposes edits), so its message box stays in the frame and only the transcript scrolls (`DesignerBubble` with the `dock` the editor measures from the diagram's frame), and the page keeps that much room at its end, so a panel opening or closing never moves or hides it; on a phone it opens over the whole screen. Where the tab is narrower than 900 pixels, the panel opens under the diagram instead. For an Editor (an admin for a service workflow) on the head version, with no run shown and a screen at least 640 pixels wide, the fields are live, and "+" slots and ⋯ card menus are shown; everyone else gets the same panels read-only, each field as text, with one reason in the diagram card's description (a reader, a deputy who is not an Editor, the trash, a service workflow for a non-admin, an older version shown with **Edit the newest version**, a run shown, a narrow screen). The edit bar (Undo, Redo, Show as YAML, Edit as YAML, Cancel, Save as a new version) appears once the working copy has changes, and while there are changes the version and run pickers are held. The working copy is the head plus a list of edit operations; the page sends them to `POST /api/workflows/{id}/edits/preview` 600 ms after the last change and draws the definition it answers through the same `diagramModel` as the read-only diagram; only the answer to the newest request counts. The preview applies the operations on the server (`src/workflows/edits.py`), validates the result in the workflow's own context exactly as saving a version does, and returns the YAML, the step changes against the base and, for the selected step, the references in scope there. The browser holds no copy of the language's rules.

The panel is built from the `editor` catalogue of `GET /api/workflows/dsl` (`editor_catalogue` in `src/workflows/dsl.py`): for the workflow and each step kind, the fields with their controls and sections, the structure (step lists, cases, branches, bindings) and the keys that stay YAML-only, which the panel shows read-only. A test classifies every language key, so a new key cannot reach the language without a place in the editor. Contract inputs carry their label, help and control in the contract's public view only; fingerprints do not change. The "+" menu reads the catalogue's `insertable` kinds with their `category`, `icon` and one-line `description`, and the catalogue's `action_groups` (`label`, `icon`, a one-line `description`, the `actions` in order, from the service of each contract in `src/workflows/contracts.py`) put every action in one group: the Action item lists the groups, each opening its actions, with **Find an action** across all of them, and a group whose actions are all unavailable comes last with the reason. The Action field of a step's panel lists the same groups (each option's `group`); `unavailable_actions` lists the actions this workflow cannot add with the reason (for `app.run_job`: the `data_app_jobs` switch, service workflows only, an app bound to a service account).

The start card's panel, **Starts**, holds only the trigger. A schedule is chosen with the shared `CadenceEditor` pattern (the agent builder's schedule picker, `web/src/patterns/CadenceEditor.tsx`): every day, weekdays, chosen days or monthly at a time, written as `cron` with a **Time zone** (the browser's zone for a new schedule, UTC for one that has none), every few hours (`every <N>h`), after the previous run (`after <N>m`, at least 15 minutes, 1 for a service workflow), or Custom, which keeps any other text as written. `web/src/features/workflows/schedule.ts` turns the picker into the DSL and back, so an existing definition opens in the picker when it can and as Custom when it cannot. The preview answers `next_runs`, the next three starts of a cron schedule worked out by the scheduler's own code (`upcoming_slots` in `src/workflows/engine/jobs.py`), and the panel shows them in the reader's clock. The goal, the description, the run limits (`budget`, `watch.max_failures`) and the bindings, listed as **Used values** with "Used by N steps", live in **Workflow settings**, in the same side panel: the editor bar's ⋯ menu and a link in the start card's panel open it, `?tab=diagram&panel=settings` opens it from a link, and the Settings tab sums them up with **Change…** (D95). They are part of the definition, so they are changed in the working copy and saved as a version, not in the Settings tab, whose settings apply at once. A problem in one of them is listed above the diagram with **Open settings**; only a trigger problem marks the start card.

Operations name steps, never positions: `set` (one field, a dotted path), `set_binding`, `remove_binding`, `insert` (the server makes the name from the title once; it never changes, and a name it picks is never a step's, a binding's, a binding kind's such as `person` or a reserved word, so a binding added later under its kind's name does not clash with the step), `move`, `delete`, `add_case`, `remove_case`, `add_branch`, `remove_branch`. A step or a branch is renamed through its `title`. A `set` that would clear or blank the key that says what a step does (`agent`, `call`, `action`, `human`, `workflow`, `by` or a control key) does not apply. Adding a binding from a field in the panel is one change: the binding and the field that refers to it, undone together. Saving sends the preview's result to `POST /api/workflows/{id}/versions` with `base_version` and an optional note, which validates again and never activates. When the head moved (the designer chat, another Editor, the refresh) or the save answers `409`, the page replays the same operations on the new head and lists the ones that no longer apply. **Show as YAML** shows the working copy's YAML with a comparison to the base; **Edit as YAML** hands the working copy to the Definition tab's editor and **Edit in the diagram** hands the text back, so a page never holds two unsaved copies.

### Designer mode

The designer chat opens from **Ask the designer**, the dock's pill in the bottom-right corner of every tab of the workflow's page, or the page header's ⋯ menu (the step panel has none). The dock belongs to the page (`WorkflowDesigner` in `useWorkflowPage`), so it stays loaded across tabs: the Diagram tab registers its editor bridge and step chip (`useDesignerSurface`); on the other tabs the page itself answers the frame with the head version's YAML and a `page` context (`designerPage.ts`: the tab, the run open on Runs with a summary of its steps and each approval's state, `decision_reason` and `decision_code`, the readiness or definition version), shown as a removable chip such as "About: run wfr_… (failed)"; a proposal made from another tab opens the Diagram tab and is applied there once its editor is live. The working copy carries the page as `page` (`app/chat/working_copy.py`, validated: a known tab, a plain run id, a positive version, a summary of at most 8000 characters, inside the same fenced untrusted block), and the designer reads the run with `workflow_run_show`, whose `invocations[].approvals` list each approval (stage, policy, state, `decided_via`, `decided_at`, `decision_reason`, `decision_code`), or answers from the summary for a service workflow, whose runs its credential cannot read. It is offered for an Editor of a non-trashed workflow (an admin for a service workflow); a reader, a deputy and a trashed workflow do not get it. It is a dock (`DesignerBubble`, a full-width sheet at 640 pixels and below) with Minimize, which keeps the chat loaded, and Close; its header switches it between the bottom of the page (fixed across the diagram's column) and the right (a fixed panel over a placeholder column of the same width, so the tab's content narrows; it starts under the tabs and, as the page scrolls, stays `--app-header-height` plus 16 px below the top of the window), and its edge is a `separator` that resizes it by drag or arrow keys. Placement, height and width are kept per browser in `localStorage` (`agnes.workflows.designer-dock`, `designerDock.ts`) and fitted to the current window (`fitDock`): the height to at most the window minus 120 px, the width to 320–720 px leaving at least 480 px of the tab's own column (measured, so the rail counts) for the diagram, and a column with no room for both docks it at the bottom without changing what is kept. `/workflows/{id}?designer=1` (the address readiness fix links use) and "Ask the designer" in the header menu open the Diagram tab with the bubble open; `?ask=<step>` prefills the composer and both parameters are then dropped from the address. The chat is the `/chat` page in an iframe (`/chat?embedded=1&workflow={id}&propose=1`), run under the `workflow-designer` profile (`app/chat/profiles.py`, gate and context in `app/chat/workflow_designer.py`). The chat page looks up the person's own `workflow-designer` sessions for that workflow (`GET /api/chat/sessions?profile=workflow-designer&subject={id}` answers the newest one, empty or not, then the latest earlier one that has messages, which the page does not use; matched on user, profile and subject, so it never returns another person's session and never archives one), continues the newest and creates one only when there is none, so a person has one designer conversation per workflow; a `session` in the address that does not match is ignored. When the newest can no longer take a message (read-only because its plugins could not be matched to the person's current plugin access, `session_plugins_changed`, or because its files still await import, `session_awaiting_import`, or closed by the designer gate), the chat page starts one new session without a notice, which becomes the newest, and leaves the old one as it was: not archived and not re-pinned to the current plugins. A new session that cannot continue either is not replaced again. **Start over** in the bubble header clears the conversation's context in place: the bubble posts `agnes:workflow-designer-start-over` to the frame, which sends `/clear`, accepted for a `workflow-designer` session whatever the `chat_clear_command` switch says (`clear_allowed` in `app/chat/context_clear.py`); the frame tells the bubble with an `agnes:workflow-designer-conversation` message whether there is anything to clear (`ready`, `empty`, or `busy` while a turn runs), and the button is disabled with that reason otherwise. A designer conversation counts `chat.max_session_tokens` from its last clear (`thread_segment_token_base`, written on every clear), and before the socket admits a message to one whose count has reached the budget, the server clears it first with a divider whose stored part carries `reason: "length_limit"`; the transcript draws that divider above the message being sent and says the context was cleared because the conversation reached its length limit. Earlier designer sessions stay in the database and are not shown. When the frame cannot open its session, it says why and offers Try again unless the person has no access (403, 404, `feature_disabled`, `workflow_trashed`). At the per-person conversation cap (`429 concurrency_cap`), it uses the chat start page's sentence, `chatLimitReached` in `errorCopy.ts`. These sessions stay out of the chat rail (`RESUMABLE_PROFILES`).

The gate runs for the session's own user and not from anything the page sends: `agent_workflows` on, the artifact a workflow, not trashed, and manage level (an Editor or the owner; deputy view grants nothing). It runs when the session is created, when it is looked up, when its runner is spawned or resumed, when a socket reattaches, and on every turn and every continuation. A designer session is never auto-approved once the check fails. A failed check is refused with a typed error (`feature_disabled`, `artifact_not_found`, `workflow_trashed`, `workflow_editor_required`) and the turn is never answered by an ordinary chat. The session context names the workflow id, its head version and its active version, never its title. The profile tells the assistant to read the workflow with `workflow_show`, change it only with `workflow_update` on the head's `base_version`, never `workflow_create` or `workflow_activate`, save once per completed explicit change request and answer a question without saving. After every save it calls `workflow_readiness` with the saved `version_number`, says which version it checked, names what blocks activation, who fixes each blocker and where, says the check was local, and points the owner to "Activate version N" on the workflow page (the designer panel's button is "Review and activate"). It composes text with references inside string inputs and checks output paths against the action contracts. `workflow_dsl` carries the same reference rules in `json_schema.description`. "Only this workflow" is an instruction, not a boundary: `workflow_update` acts with the person's own rights on any workflow they can edit, and the panel reacts only to saves of the workflow it shows.

**Proposing, not saving.** A turn sent from the bubble carries the page's working copy (`working_copy: {artifact_id, base_version, yaml, selected_step?}` on the user message, at most 256 KB; `selected_step` is the step whose panel is open while the newest version is being edited (no run and no older version shown), a step name or nothing, and the designer reads it as the step "this step" means, never as a request by itself; accepted only on the owner's designer session for that workflow and refused otherwise with `working_copy_invalid`, `working_copy_unsupported` or `working_copy_too_large`; composed by `app/chat/working_copy.py` as a fenced, untrusted block that is hidden from what the person sees and hashed in the admission digest). That turn changes the workflow only with `workflow_edit_preview` (`working_copy: true` plus `ops`: the server reads the working copy from that turn's own message, so the model never retypes it; on zs-test that retyping was 20 of the 35 seconds of a one-line change) and never calls `workflow_update`; it is told not to call `workflow_show` or `workflow_validate` either, since the preview checks the result. In a designer session the workflow tools are marked always loaded (`_DESIGNER_TOOLS` in `app/chat/tool_search.py`) on every native tool listing, so the model does not look them up with a tool search first. The designer's sandbox runs Claude Code with `CLAUDE_CODE_PROMPT_CACHE_TTL=1h`: a person who reads the diagram for a few minutes and comes back finds the conversation still cached, instead of paying to write the whole prefix (about 47k tokens, $0.24 on Opus 5.5) again after 5 minutes; the 1-hour writes are priced at 2x input in the ledger and the daily spend. The frame names the step a tool works on in plain words (`stepLabels.ts`: **Reading the workflow**, **Checking the change**; while a call is being written, **Drafting the change**). A reload keeps the work: the editor stores its working copy (the start, the operations and which designer turn made each group) in `sessionStorage` under `agnes.workflows.working-copy.<id>` and restores it with a toast, clearing it on save, discard and when the editor unmounts; the dock reopens if it was open (`agnes.workflows.designer-view.<id>`), so a turn still running reattaches; `agnes:workflow-proposed` carries `proposalId` (the tool call id) and `turnId`, the page applies a proposal id once (`agnes.workflows.designer-proposals.<id>`), and a later proposal of the same turn replaces the earlier one even after a reload. A replayed preview takes its `baseVersion` from the call's `base_version`. An answer an update interrupted offers **Ask again** (`reask` on the notice). The page and the frame talk with `postMessage` on the page's own origin: the frame sends `agnes:workflow-frame-ready`, the page answers with `agnes:workflow-working-copy` and sends it again whenever the working copy changes (the head's YAML when there are no changes), and the frame posts `agnes:workflow-proposed` with the ops of each successful `workflow_edit_preview` of that workflow. The page applies a proposal to the working copy as one undoable change (a later proposal in the same turn replaces the earlier one), marks the changed cards for a few seconds and offers Undo in a toast; the person saves as after a hand edit. A designer turn without a working copy ("Shall I make this a workflow?" or a plain chat) saves with `workflow_update` as before, and the frame then posts `agnes:workflow-saved`. On a service workflow the chat's credential is refused by every instance route (inside a chat request the admin gate is closed, so the admin is no admin there), and it gets no more rights. The session context says the workflow is a service workflow (`SERVICE_WORKFLOW_NOTE` in `app/chat/workflow_designer.py`), and the designer works from the working copy. When MCP `workflow_edit_preview` is refused (403 or 404), it asks `POST /api/workflows/{id}/edits/propose`, which answers `{"handed_to_page": true, "checked": false}` only for the credential of that workflow's own designer chat session, owned by the caller while they are still in the Admin group (read as membership, since the chat request closes their admin gate), while the feature and service operations are on, the workflow is not trashed and it is a service workflow, and 404 to everyone else; it reads and saves nothing (`check_proposal`). The frame passes the operations to the page as for any proposal, and the page checks and applies them through the preview route with the signed-in admin's web session, which is the authorization that counts. The per-turn designer gate (`check_session`) reads the session owner's admin membership as the person, so an admin's designer session on a service workflow passes it. The designer is offered only while Workflows are on for everyone (the `agent_workflows_authoring` guard); with only service workflows on, a designer session is refused, so the page leaves it out. The first message of a new workflow never goes into the frame's address (a description is private and an address reaches access logs): when the frame posts `agnes:workflow-frame-ready`, the page answers with `agnes:workflow-first-ask` (`{artifactId, text}`, at most 4,000 characters). The frame takes one per mount, and the chat sends it once the conversation has loaded and only when it has no messages yet; otherwise it drops it. So Try again or a reload sends it if it never went out. Start over drops it for good, so the conversation it clears never gets it. While a step is open in the editor (the newest version, no run or older version shown), the dock's header shows **About:** with the step's title, and the working copy carries that step as `selected_step`; clearing the chip stops sending it until another step is opened. `?ask=<step>` still prefills the composer with a message naming the step ("Change the step “Notify finance” (`notify_finance`): "), filled through `q=` and never sent.

"Restore version K" shows only after the designer saved a version in this visit (`agnes:workflow-saved` with a version) and only while that version is the head. It saves version K's definition as a new version through `POST /api/workflows/{id}/versions/{k}/restore` with the head the page saw as `base_version`; the server computes K as `undo_target` (see the restore route). A newer head answers `409`, the page refetches and says so, and nothing is retried; a version that no longer validates shows its problems and saves nothing.

