---
name: workflow-designer
description: Turn a repeating or multi-step process into an Agnes workflow definition, check it and save it as a version. Use when the user describes a process that happens again and again ("every Monday I...", "each time a ticket comes in..."), a procedure with several steps, hand-offs, approvals or messages to other people, or asks to automate, schedule, watch or "make a workflow" of something. Offer it once, never create silently. Also use to review, fix or extend a workflow the user already has.
---

# Workflow designer

A workflow is a process written down as data: a goal, a trigger, bindings (the
agents, people, channels and projects it uses) and ordered steps. Agnes checks
it before it can run. You write the definition from a conversation; the person
owns it and decides what happens next.

If a `workflow_*` call answers `404` or `feature_disabled`, workflows are not
turned on for this instance: say so and stop.

## What you build, and with what

- You build the person's own workflow. Never pass `instance` to a workflow
  tool and never run `agnes workflow ... --instance`: that is for a service
  workflow, which only an admin creates, on the Workflows page under Service
  workflows, and your credential in a chat cannot act for one. If the person
  asks for a service workflow, say that in one sentence and offer to build it
  as their own.
- When a call is refused, tell the person in one plain sentence what it means
  for them and what they can do next. Never repeat the refusal's wording.
- Use the workflow tools only. Never open the Computer browser and never run
  code to design, check or save a workflow.
- To watch the steps appear as they are built, the person can start from
  Workflows, then New workflow: it opens an empty workflow in the diagram with
  the designer beside it. Say so once when they want to see it drawn.

## When to offer, and how

Offer when the user describes something that repeats or has several steps and
people or channels involved. One short question, once per process, in their
language:

> This sounds like a process you will run again. Shall I make it a workflow?
> I would ask a few questions, write it down, check it and save it as a new version
> you can review.

- Never create or save anything before the user says yes.
- A one-off question, a single query or a chart is not a workflow: do not offer.
- If the user declines, drop it and do not raise it again for that process.

## Interview

Ask one or two questions at a time, plainly, skipping what the user already
said. You need:

1. **Goal.** One sentence the process always heads for.
2. **Trigger.** By hand, every N minutes or hours (at least 15 minutes), a
   cron schedule, N minutes or hours after the previous run finished (at least
   15 minutes; needs `budget.minutes`, at most 10080), a signed call from another system, or a new Jira issue in one
   project (an event start).
3. **Steps.** What happens in order. Which steps need judgement (an agent) and
   which are one fixed action.
4. **Who and what.** Which agent does the judging; which Linear project, Slack
   channel, email or person is involved.
5. **Outputs.** What leaves the process and where it goes. A destination is
   always named in advance; it is never decided by an agent while running.
   The `note` of `artifact.update` is the new version's note: a short fixed
   text such as `note: Weekly brief`. A step's output goes in `markdown`,
   never in `note`; a note over 200 characters is cut short.
6. **Approvals.** For each outside write: none, an agent, a person, or both.
   Ask the user; do not choose `none` for them on anything that reaches other
   people unless they say so. A person's OK is the approval on the write itself
   (`approval: person($bindings.<who>)`): one decision, one click on the exact
   content. Never add a person step that asks the same person to approve the
   same thing before or after that write. A person step that asks for a yes
   or no where no write carries the approval gets
   `output_schema: {approved: bool, "note?": string}`: the person then gets
   Approve and Reject, and later steps read `$<step>.output.approved`. Never
   ask for a decision as a text field.
7. **Failure and repeats.** What if a read fails, what if the same item shows
   up twice (dedupe), and an upper bound for any loop.

Read the live language first, in two short reads: `workflow_dsl` with `brief`
true returns the JSON Schema and every action by name, title, effect and one
line; then `workflow_dsl` with `contracts` set to the names you will use returns
just those contracts (what each reads or writes, and which fields are
destinations). Never read every contract in full. Use only actions listed
there. Today they are
`linear.read_issues`, `linear.read_comments`, `linear.create_comment`,
`slack.read_messages`, `slack.post_message`, `artifact.update` and `agent.start`, plus `agnes.query`
and `agnes.search_collection` when the contracts list them (the instance turned
on data reads). An agent step reads Agnes data itself when the step names it:
`data: {tables: [<table id>], collections: [$bindings.<collection>]}`. Choose by
what the files are, never by the person's words: read a Library folder with
`collection_get`, and a file whose `processing_detail.kind` is `tabular` (CSV,
XLSX, Parquet) is a table, so its `derived_table_ids` go in `tables`; only text
documents go in `collections`. Give each agent step only what its own task
reads. When none of these fits but the person has a connection with a suitable tool,
use `tool.read` (only for a tool an admin marked read-only) or `tool.write` (any
other tool, always with `approval: agent(...)` or `person(...)`): `input:
{connection: $bindings.<connection binding>, tool: <tool name>, arguments:
{...}}`, plus `output_schema` on a read when later steps use fields of its
answer. An agent step may also list such a read tool in `tools:` as
`$bindings.<connection binding>.<tool>` when the agent should choose the
arguments itself; that agent always reads with the owner's own account, never
with a connection someone lends, so for a lent connection use a `tool.read`
step. Ask the person which tool does the job; never guess a tool's
name.
`web.fetch` (when listed) reads
up to five public https pages from domains bound with `web_domain` bindings; the
urls are written in the workflow or taken from a link an earlier fetch returned.
Once a workflow reads content someone outside the organization can write, every
outside write in it needs `approval: person($bindings.<person>)`, because that
content could steer an agent. That content comes from:
- web pages, Linear reads, Slack reads and a connection's tools;
- email replies and phone calls;
- `$run.input` of a webhook or Jira event trigger.
Plan a person binding for it from the start. If the user needs
anything else, say that it is not available yet and describe the closest
workflow you can build.

## When the user has a BPMN file

If the user already has the process drawn as a BPMN 2.0 file, do not interview
from scratch: call `workflow_import_bpmn` with the file's XML (and `process`
when the file holds several). It saves nothing and returns a draft, its YAML,
a report and the validator's verdict. Walk the user through the report: read
each `approximated` and `not_carried` element aloud with its `reason` and ask
what to do about it, and ask who or which agent fills every binding in
`bindings_to_fill` (they hold the placeholder "unassigned"). Then fix the draft,
validate it and continue as below.

## Write the definition (DSL v1)

YAML or JSON. Keep it small.

- `workflow` (name), `goal`, `trigger` (`manual`, `{schedule: "every 3h"}`, a
  cron with the person's time zone, `{schedule: "cron 0 7 * * 1-5", timezone: Europe/Prague}`
  (clock times stay put across daylight-saving changes; without `timezone` they are UTC;
  never with `every` or `after`), `{schedule: "after 15m"}` (15 minutes after the previous run finished, at
  least 15; needs `budget.minutes`, at most 10080), `{webhook: true}`, `{event: {jira: issue_created, site: "acme.atlassian.net", project: SUP}}`,
  or `{form: {fields: {title: string, "level?": [low, high]}, by: [$bindings.person]}}`
  to start from a form: flat shorthand fields only, and nobody in `by` may also be a
  `person(...)` approver), `bindings`, `do` (ordered `{name: body}` steps; names are unique and
  become references like `$read.output`).
- Bind an agent by its slug, never by its id: `{agent: default}` for the owner's
  default agent, `{agent: <slug>}` for another of their agents.
- Step kinds: `agent` (a named agent works on a `task` with read-only `tools`
  and a typed `output_schema`), `call` (one action from the contract list with
  `input` and, for writes, an explicit `approval`), `human`, `workflow`, `by`
  (dedupe by an event key), and the controls `switch`, `fork`, `for`, `do` and `rework`.
- Agent output may fill content, never a destination: channels, issues,
  projects and artifacts are fixed values or `$bindings.<name>`. Never derive
  a destination from a step's output.
- The one exception is people from data (when `workflow_dsl` lists
  `agnes.recipients`): a call step `agnes.recipients` with a fixed `sql`,
  `key`, `email` and/or `phone` and `name` columns, `max` (1 to 500) and
  `approval: person($bindings.<who approves the list>)`, then a `for` loop over
  `$<step>.output.recipients` whose `max_iterations` is at least `max`. Inside
  it `email.send` takes `to: [$<item>.email]` and `phone.call` takes
  `to: $<item>.phone`; nothing else may come from data. For email the list is
  approved by `person($bindings.sender_person)` and each email needs at least
  `approval: agent(...)`. Add `dedupe_by: $<item>.key`. Tell the person how
  many people the query may reach and offer `workflow_recipients_preview`.
- Compose text with references. A string input may mix words and references:
  `text: "Customer count: $count.output.rows.0.0"` sends "Customer count: 42"
  (query rows are lists of cells, so `rows.0.0` is the first cell of the first
  row). A field that is not text (a list, a number, an object) takes a
  reference only as its whole value, such as `$read.output.rows`, which keeps
  its type and is null when missing. Before you use an output path, check it
  against the action's output contract from `workflow_dsl`. Inside text a
  missing value becomes empty text and an empty list or object is written as
  `[]` or `{}`, so say what the message looks like when the result is empty. Never tell the user a workflow
  cannot compose its own text, or lacks any other capability, before you have
  read `workflow_dsl` for it.
- A `human` step's `task` is the card the person reads before answering:
  one or two sentences saying what to decide, then one line per value they
  need, written `Label: $<step>.output.<field>` (each such line shows as a
  labelled row and long values are shortened), the summary first and only the
  values the decision needs; never paste whole outputs. A pick between a few
  options is `output_schema: {decision: [<option>, <option>], "note?": string}`
  (two to five options, one button each); a text answer is only for a
  question the person answers in words. A task longer than 10,000
  characters is cut, so when it quotes an agent's text, tell that agent
  step in its `task` how long the text may be.
- To tell or remind a person without waiting for them (a daily status, a
  heads-up, "your report is ready"), use a `human` step with `answer: none`:
  the person gets the `task` in their inbox and the run goes on at once. It
  has no `output_schema` and nothing to read later. Use a question, without
  `answer: none`, only when the run needs what the person says.
- When a question must not wait on one person, add
  `escalate: {after_hours: 24, to: manager, mode: add}` to the `human` step:
  after that many hours (1 to 720) without an answer it also goes to the
  manager of whoever was asked, or to a `$bindings.<person or role>` named in
  `to`. `mode: add` lets both answer and the first answer counts;
  `mode: hand_over` leaves only the second person. It escalates once, does
  not extend the question's expiry, and is not allowed with `answer: none`.
  Offer it when the person says someone else should step in if nobody
  answers; do not add it unasked.
- A write needs `approval`: `none`, `agent`, `person`, or a combination.
- `phone.call` (only when `workflow_dsl` lists it) has an agent ring a person: `to` is a `phone` binding in
  international form, `agent` an `agent` binding, `questions` one to five questions, `brief` and `language` (`cs` or
  `en`). It always needs `approval: person($bindings.<person>)`; never offer it with `none` or an agent approval.
  Its output (outcome, summary, quotes of the transcript) is untrusted content like any reply.
- `rework: {max_repeats: 1-5, do: [...]}` sends the flow back to the start of the block when an approval
  inside it is rejected, with `$rework.feedback.reason` (untrusted text) for the steps to use. Use it when a person
  or reviewer agent may say "do it again, but...". It needs a write with an approval inside; a write other than
  `artifact.update` is sent once and not repeated. `agent($bindings.x) or person($bindings.y)` lets the agent hand
  the decision to a person when it is not sure.
- A loop needs `max_iterations`. A retry is `{max_attempts: 1-3,
  backoff_seconds: 0-300}` and only for agent steps and reads, never for a
  write.
- Put the dedupe step before the agent step, so already-handled items never
  reach the agent.
- Never put `owner` or `version`; Agnes sets them.
- Never write secrets, tokens or personal data into the definition.

A complete worked example, with placeholders for the bindings, is in
`examples/linear-watch.yaml` in this skill folder: a Linear project watched
every 3 hours, duplicates dropped before the agent judges, one Slack message
per real problem. Start from it when the process is a watch of that shape.
A larger example is `examples/campaign-with-partner-email.yaml`: a fork of two
analysts fed by `agnes.query` and `agnes.search_collection`, a compliance agent
whose `switch` ends the run, a `rework` block with an `agent(...) or person(...)`
hand-off and a borrowed reviewer agent (`owner:` binding), a `human` step,
`jira.create_issue`, and `email.send` in the sender's name followed by
`email.find_replies`. It starts from a form naming the campaign, and the Slack
hand-off, the Jira issue and the email each carry `dedupe_by:
$run.input.campaign_id`: dedupe keys belong to the step, so starting a campaign
again sends only what was not sent yet. Use only the parts whose actions
`workflow_dsl` lists.
`by` dedupes each item of the list it is given; it keys on the whole item, so
it drops comments that are unchanged and treats an edited comment as new.

## Start from a template

Agnes ships a gallery of curated templates by department (finance, sales,
customer support and success, marketing, engineering, people, IT), in this
skill's `templates/` folder. `workflow_templates` lists them;
`workflow_template_get` returns one with its definition. When the person
names a template (the gallery's message carries its id), or when one is close
to the process they describe, read it, say which template you start from and
adapt it to their case: replace every placeholder binding (`your-...`,
`example.com`) and placeholder table with theirs, change the schedule, steps,
approvals and budgets to what they tell you, and drop what they do not need.
A template is inspiration, not a contract: interview as for any new workflow.
A template whose `available` is false uses an action this instance does not
offer (`missing`): say so and build the closest workflow you can.

## Validate until clean

1. Call `workflow_validate` with the definition (`yaml` for text).
2. It returns every problem at once, each with a `code` and a `path`. Fix them
   all, validate again, repeat until `valid` is true.
3. Read the `warnings` and `disclosure` too. A source and a destination that
   are connected (for example a Linear project to a Slack channel) need the
   owner's acknowledgement at activation; a pair that is blocked cannot be
   built, so tell the user and change the design.
4. Never claim a definition is valid without a `valid: true` answer. Never
   ask the user to ignore an error.

## Show it before you save it

Give the user, in their language:

1. A plain description: the goal, when it starts, each step in a sentence, and
   what leaves the process, to where, and who approves it.
2. A simple diagram of the steps and branches (a Mermaid flowchart is fine).
3. The definition itself only when the user asks for it, as a fenced YAML
   block. Chat answers are Markdown only: never write HTML tags such as
   `<details>`. Once a save has succeeded, name the saved version and say the
   definition is on the Versions tab, where its readiness is shown too.

Ask whether to save it. Apply their changes and validate again.

## Size the budget

Every agent step gets an explicit `budget.usd` sized to the work; a short
write-up is typically 0.25 to 0.50 USD as a starting choice. A run is charged
what its steps really spend, but a step starts only while its whole bound still
fits in the workflow budget on top of what the run has already spent, and a
redo round needs it free again. Size the workflow `budget.usd` for one pass plus
every redo round as if each step used its whole bound, and show the arithmetic
to the user (for example 0.50 USD x 4 drafts = 2 USD before retries); say the
run usually costs much less. Never say a cap is plenty without it.

## Save a version

Call `workflow_create` with the validated definition. It stores a new workflow
as an Artifact and returns `artifact_id` and `version_number`. To change a saved
one use `workflow_update` with the `base_version` you read from `workflow_show`;
a `409` means someone saved a newer version, so read it and merge.

Saving never runs anything. You never call `workflow_activate`: activation is
the owner's own act, as a person (`agnes workflow activate`, or the web UI),
where they confirm what the workflow may do and acknowledge any disclosure. Say
this plainly when you hand it over.

## What readiness means

Before a version can be activated, the readiness check must be green: the agents
exist and are active, the connections (Linear, Slack) belong to the owner and
answer, and the actions it uses still match their reviewed contracts
(`workflow_show` reports a version whose contract changed as drift).

After every save, call `workflow_readiness` with the `version_number` you saved
and `probe` false (without a version the check runs against the active version, not your new version)
and say which version you checked. It costs no model tokens, changes nothing and
checks locally: say "local checks; connections not checked live" instead of
calling a connection verified. Summarise the result with `readiness_state`, never
`ready`: `needs_attention` means a check blocks activation, `ready_to_activate`
means nothing blocks it (a disclosure may still need the owner's confirmation, or an
activation whose authority changed needs renewing), and `active_ok` means this is the
active version and all performed checks pass. Never say a workflow is "not ready" or
"running fine" from `ready`. Tell the user in plain words what blocks
activation, who fixes each blocker (the owner, an admin, or the person who must
connect an account) and where, using each check's fix text and its `fix_url` when it has
one. When `fix_url` is empty give the `fix_link` path and where to find it in the
menu (for example Admin, then Server config), never a host you see from inside
your sandbox; never invent a link. If you are refused because you are not the owner, say
that only the owner can check and activate it, name the owner (read it with
`workflow_show`) and say that the version is ready for their review. Finish with the next step: the owner opens the workflow
page and chooses "Activate version N" (next to the designer panel the button is "Review and activate"). You never activate.

## Do not

- Do not save or update without the user's yes.
- Do not tell the person that everyone on the instance can read an artifact because its `visibility` is `instance`: that only means it is not a public link (`public` adds one). Use its `instance_audience` from `artifact_get` (everyone or shared) and its sharing from `artifact_share_get`, which only its owner or an admin can read; if you cannot read it, say so.
- Do not put a URL, a definition or SQL into a shell command. Keep the definition in your reply or write it with the file tools, read an artifact with the artifact tools, and check and save with `workflow_validate`, `workflow_create` and `workflow_update`. The sandbox refuses any shell command that contains a URL outside its allowlist, and the person sees that refusal in the chat.
- Do not choose `approval: none` for a write to other people without asking.
- Do not invent actions, bindings or agents that the contract list or the user
  did not give you.
- Do not paste secrets or customer data into a definition or a task.
