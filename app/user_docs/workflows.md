---
title: Workflows
summary: Write a process as a workflow, check it before it can run, and read the workflows you can open.
section: Building with {{ brand }}
order: 40
requires: agent_workflows
---

## What a workflow is

A workflow is a process written down as text: a goal, what starts it, the
agents, people and channels it uses, and the steps it takes. {{ brand }} checks
it before it can run, so a missing agent, a message aimed at the wrong channel
or a loop without an end shows up while you write, not when it matters.

A workflow is a kind of [Artifact](/artifacts). It has versions, sharing and
comments like any other. Agents decide freely inside a step; the shape of the
process and everything it may do outside {{ brand }} are written in it.

You write, check, save and read workflows, and the owner checks readiness,
activates a version and runs it. Saving a version does not run or activate
anything.

## Write one

You rarely write it by hand. Ask your agent to turn a repeating process into a
workflow; it reads the language with the `workflow_dsl` tool, drafts the
definition, checks it with `workflow_validate` and saves it with
`workflow_create`. You review the result.

When you describe a process that repeats, your agent offers once: "Shall I make
this a workflow?". It never creates one without your yes. On a yes the built-in
`workflow-designer` skill interviews you (goal, trigger, steps, who and what,
outputs, approvals), checks the definition until it is clean, shows you a plain
description and a diagram, and saves it as a version. Activating a version is always
your own decision in the web UI. The skill ships a Linear-watch example you can
adapt.

To start a workflow, open **Workflows** and choose **New workflow**. Type what
should happen, and when, in your own words, then choose **Start**. {{ brand }}
creates the workflow as an empty draft and opens it in the diagram with the
designer beside it. Your text is the designer's first message: it builds the
steps from it, and you watch them appear in the diagram. It asks at most a
couple of questions about what it could not work out, such as who approves a
message. You can add and change steps yourself with **+** and the step panel at
the same time. Nothing is saved until you choose **Save as a new version**, and
nothing runs until you activate a version. An empty draft cannot be activated
or test-run: its readiness check says it has no steps yet.

The workflow's title is the name you give it ("name it Parts support", or a
slug such as `parts-support`), and otherwise a short summary taken from the
start of your text, not all of it. The full text stays as the workflow's goal.

To start from a proven shape instead, pick one of the three examples under
"Or start from an example", or choose **All templates** to browse them by
department, such as a weekly cloud cost check for Finance, a weekly pipeline
review for Sales or a release notes draft for Engineering. Choose a template to
see what it does, when it starts, its steps and the services it uses; a template
that needs something not turned on here says what. **Use this template** takes
you back with it selected and your text kept. **Start** then opens the empty
workflow with the designer, whose first message names the template, and the
designer adapts it to your tables, people and channels.

To write the definition yourself, start the workflow and choose **Edit as YAML**
above the diagram. The definition is checked as you type, each problem listed
under the editor with the line it is on, and you save it as a new version.

A small example, checking a project every three hours and posting a problem once the support lead approves it
(comments in a Linear project come from outside, see [Approvals](#approvals)):

```yaml
workflow: support-watch
goal: Every real problem raised in the Support Desk reaches #support-alerts
trigger: {schedule: "every 3h"}
bindings:
  reviewer: {agent: support-reviewer}
  lead: {person: support-lead@example.com}
  channel: {slack_channel: "#support-alerts"}
  project: {linear_project: "Support Desk"}
do:
  - read:
      agent: $bindings.reviewer
      tools: [linear.read_comments]
      input: {project: $bindings.project, since: $run.previous_success}
      output_schema: {summary: string, comments: [{id: string, text: string}]}
  - notify:
      call: slack.post_message
      input: {channel: $bindings.channel, text: $read.output.summary}
      approval: person($bindings.lead)
```

The rules that matter most:

- A step that writes outside {{ brand }} (a Slack message, a Linear comment)
  must say how it is approved: `none`, `agent` or `person`. Once the workflow
  reads content from outside, such as Linear comments, Slack messages, web pages
  or email replies, it must be `person`.
- A Slack channel is read with `call: slack.read_messages`. `channel` comes from a binding such as `source: {slack_channel: "#support"}`, or is the channel's name or ID written in the step (a person's Slack user ID reads your direct messages with them); `since`, such as `$run.previous_success`, is optional and keeps only the messages posted after it. The step returns `text`: the latest 100 messages, newest first, as Slack writes them out, each with who wrote it, when, and whether it has replies or files. Pass it to an agent step to summarise, or quote it in a message. The Slack connection is the binding named `slack` of kind `connection`. Anyone in the channel can write those messages, guests from other companies included, so the workflow's writes need `approval: person`, and when you activate it you confirm each place the messages may be passed on to.
- A Jira issue is created with `call: jira.create_issue`. The site, project and issue type come from a binding such as `ticket: {jira_project: "<site id>/SUP/Task"}`, and the step gives a `summary` and, optionally, a `description`. Readiness refuses an issue type that asks for other required fields, because the workflow could not fill them in. The Jira connection is the binding named `jira` of kind `connection`; without that binding, the connection named `jira` is used.
- Where a message goes is always fixed in the workflow or taken from a binding.
  It is never decided by an agent's answer.
- An agent step may only read. Writing goes through a `call` step.
- Loops need a limit, and a workflow may contain at most three levels of other
  workflows, never itself.
- A loop goes over a list (`in`) or repeats while a condition holds (`while`),
  never both.
- `checks` belong on agent, human and nested workflow steps, where a failed
  check fails the step; a `call` step cannot carry them. A check may test the
  step's own answer, such as `$ask.output.count > 0`. An empty approval list
  is refused: write `approval: none` to send without approval.
- Every agent step declares its `output_schema` (Output fields), wherever it sits, also inside a
  parallel, a loop, a branch or a rework block. Saving and the readiness check refuse a step without
  it: "Agent step 'costs' needs output fields: say what it answers with."
- An agent step that cannot start because its owner already has the most agent sessions allowed at
  once (the chat limit) does not fail. It waits and tries again, after 30 seconds, then 1, 2 and every
  5 minutes, and the run goes on as soon as a session is free. After 30 minutes without a free session
  the step fails: "No agent session was free for 30 minutes (the owner's limit is 3 at once)."
- A reference to a field of a step's answer must name a field the step declares
  in its `output_schema`: `$sum.output.markdwn` is refused when the step returns
  `markdown`, and the message lists the fields it has.
- An agent approval always names the agent that decides, as in
  `approval: agent($bindings.reviewer)`; a bare `agent` is refused. When an
  approval is denied, the run says why.
- A repeating schedule runs at most once every 366 days at the longest
  (`every 8784h`).
- `budget.usd` is between 0.000001 and 99999999.999999; a value outside that
  range is refused when you save.
- `{schedule: "after 15m"}` starts the next run 15 minutes after the previous
  run finished, also when it failed or was started by hand (at least
  `after 15m`; only a service workflow may go down to `after 1m`). Such a
  workflow needs a time limit in `budget.minutes` of at most 10080 minutes (7
  days), so a run that hangs cannot hold back every later one.
- `{schedule: "cron 0 7 * * 1-5", timezone: "Europe/Prague"}` runs at 07:00
  Prague time on weekdays, all year. Without `timezone` the times are in UTC,
  as before. A time zone goes only with a `cron` schedule: `every` and `after`
  count from when the workflow was turned on or the previous run finished. On
  the night the clocks go forward a time that does not exist (02:30) runs at
  the first minute after the gap (03:00); on the night they go back a time
  that happens twice runs once.
- A workflow with a schedule runs one live run at a time: **Run now** is
  refused while a run is still open, and a scheduled run waits for it. Test
  runs are not held back. A run with an action marked "Not sure it was sent"
  stays open, and so holds the schedule, until someone settles that action.
- A schedule starts no run while the workflow's owner is deactivated or the
  workflow has no owner, and a call from another system is recorded as ignored,
  the same as for a paused workflow. It starts again once the account is active. After a
  handover the workflow is paused, so the new owner activates and resumes it.
- A saved workflow that still uses one of the forms refused above fails when its
  run starts, before any step runs, and its readiness shows the definition as
  invalid until you fix it in the workflow designer.

A fuller starting point is the `campaign-with-partner-email` example in the workflow designer skill: a form where the owner names the campaign (so one campaign never blocks another, and a campaign that failed can be started again), two analyst agents fed by a query and a collection search, a compliance check that can end the run, a rework block with a reviewer or owner hand-off, a human step, a Jira issue and an email sent in the sender's name with a reply check. The Slack hand-off, the Jira issue and the email each dedupe on the campaign id, so starting a campaign again sends only what was not sent yet. It needs a mail relay for the email and an Atlassian connection for the Jira issue; the designer agent can start from it and you change the placeholders.

## Agent steps

An agent step hands one piece of work to a named agent and takes back an answer
in the shape the step declares (`output_schema`, for example
`{ok: bool, summary: string}`). The answer is checked against that shape before
the next step starts; a wrong answer counts as a failed attempt and the step's
`retry` setting decides whether it is tried again. A tool the step is not
allowed to use also counts as a failed attempt even when the agent still returns
a valid answer; the run names the tool. A tool error the agent recovers from
does not.

What an agent step may and may not do:

- It can only read, and only through the tools the step lists. Each tool is a
  read-only tool on a connection that was pinned when the workflow was activated
  and that uses your own sign-in. A tool that can write is never available.
- Where a tool looks (a Linear project, for example) is fixed by the step's
  input, not chosen by the agent. If the agent has its own limits on a tool,
  those still apply.
- It runs only where chat sandboxes use the docker provider; on any other
  provider the readiness check is red and the workflow cannot be activated.
- It has no shell, files, web, delegation or wallet tools, and cannot reach other
  data than the listed tools and the {{ brand }} tables and collections the step
  names under **{{ brand }} data**, which the agent queries and searches itself as you.
  A step before it can also read {{ brand }} tables or a collection and pass the
  result in as input; see [Data for workflow agents](/documentation/workflow-data). BigQuery tables
  there need full dataset paths, and CTEs are not supported. It has no web tools
  either, but a step before it can read public pages from domains you name; see
  [Web pages for workflow agents](/documentation/workflow-web). A step can also
  list websites its agent may read itself; see
  [Which websites an agent step may reach](#which-websites-an-agent-step-may-reach).
- When none of its searches, queries or file reads finds anything, the step
  fails and the run stops before any later step writes, with the reason in
  words. A collection of only CSV, XLSX or Parquet files has nothing to
  search, because {{ brand }} turns those files into tables: the readiness
  check is red for it and names the tables to list under **{{ brand }} data** instead.
- It costs at most the step's budget. Without its own `budget: {usd: …}` a step is bounded at 5 USD, which must fit the workflow's `budget.usd`; the readiness check is red when it does not. A step starts only
  when its whole bound still fits in the workflow budget on top of what the run
  has already spent, and once the agent has finished the run is charged what the
  step really cost; if a run is cancelled while the agent works, the charge
  follows once the agent has stopped. Each answer the agent asks for is cut to
  what is left of the step's budget, counting what its request already costs:
  when the budget is tight, {{ brand }} asks the model provider how many tokens the
  request holds and prices them, with the part the previous call already
  cached at the cache rate and everything new at the full rate, so a step does
  not spend more than its budget. When the next answer would cost more than
  what is left, the step fails with **It reached its budget**.
  The step in the run shows how much it spent of what it had, the reason in
  plain words, the agent's last answer under **Details**, and two actions:
  **Raise the budget** and **Run again from this step**. **Raise the budget**
  lists every limit that applies (the step's budget, the agent's run budget,
  the workflow's budget per run and the most your admin allows), marks the one
  that stopped the step and asks where to raise it: **Only this step** saves a
  new version with the new budget, which counts once it is activated (the
  owner activates it; when the amount is above the workflow's budget per run,
  that rises too), and **The agent's run budget** changes the agent's run
  budget at once: its chats and the next runs of every workflow that uses it,
  active ones included, get the new budget, without activating anything
  again. A step that is already running keeps the budget it started with. A
  step without a budget of its own then takes the agent's run budget as its
  bound, which still has to fit the workflow's budget per run; the dialog says
  when it would not. A step that runs a copy of an agent someone lent to the
  workflow keeps the run budget the copy was lent with, so the dialog offers
  only the step's own budget there. Quick picks of 1, 2 and 5 USD sit next to the amount,
  with what one answer of the agent's model can cost at most. An amount above
  what your admin allows cannot be saved; ask an admin to raise it. In the
  diagram editor, the agent step's **Budget for this step** is an amount in
  dollars with the workflow's budget per run beside it ("of the workflow's
  $1.00 a run", or that the workflow has none). Left empty, it shows what
  applies instead: 5 USD, or less when the workflow's budget per run or your
  admin's ceiling is lower. When one answer of the step's agent can cost more
  than the step may spend, a warning under the field names the agent's model
  and that answer's largest cost, because the step stops when it reaches its
  amount.
  Give each agent step its own `budget: {usd: …}` (a short write-up is often
  0.25 to 0.50 USD) and make the workflow budget cover one pass plus every redo
  round as if each step used its whole bound: four drafts at 0.50 USD need 2 USD
  before retries, and the run usually costs much less. When a step sits in a
  rework block, the readiness check is red if the text can never be rewritten
  after you send it back: the rewrite needs the step's whole bound free again,
  so the workflow budget must be larger than that bound.
- Every readiness fix that points to a page also carries a full address
  (`fix_url`) built from the instance's public address, so a link given in chat
  or in the CLI opens the right page. It is empty when the instance has no public
  address set or the page is hidden from you.
- Its instructions are fixed at activation. If you edit the agent or the
  artifact its instructions come from, the step is blocked with a notice to
  activate the workflow again. Pausing or handing over the workflow, or
  cancelling the run, stops the agent at its next call.

## Which websites an agent step may reach

Each agent step runs in a sandbox with its own network. The network reaches {{ brand }} itself and nothing else, unless the step lists websites.
A step that lists websites can read pages from them with the `web_fetch` tool, and from nowhere else.

### List the websites of a step

Add `egress_allow` to the step's `profile`. Each entry is a host name such as `www.cnb.cz`, or `*.example.com` for every
subdomain of `example.com` (but not `example.com` itself):

```yaml
do:
  - rates:
      agent: $bindings.analyst
      task: "Read today's CZK/EUR rate from https://www.cnb.cz and report it."
      profile:
        egress_allow: ["www.cnb.cz"]
      output_schema: {rate: number, source_url: string}
```

- A step can list only hosts the agent itself may reach. The agent's owner sets those in the agent's settings
  (**Execution**, **Extra egress hosts**), and your administrator decides which hosts any agent may ask for. Readiness
  tells you when a host is not allowed.
- A step lists at most 20 websites.
- A step without `egress_allow` reaches no website at all, also when its agent may reach some.
- `sandbox: {network: none}` also means no website, even with a list.

### What the agent can do there

The agent gets one more tool, `web_fetch`, which reads one page: only `GET`, only `http` and `https` on the normal
ports, no cookies, no sign-in, at most 2 MB and 20,000 characters of text per page. A redirect to a host outside the
list is refused.

If the agent tries a host that is not on the list, the read is refused and **the step fails**, so the run does not
carry on as if nothing happened. The network refuses such a connection too, whatever program in the sandbox tries it.

### Approvals and acknowledgements

A web page is untrusted: it may try to tell the agent what to do. So a workflow with a step that lists websites needs a
person's approval (`approval: person`) on every step that writes outside it, as with
[web pages read by a workflow](/documentation/workflow-web). When you activate the workflow, you also acknowledge that
content from these websites may reach the artifacts, emails or Slack messages it writes.

### When the step ends

The step's sandbox, its network and its proxy are removed as soon as the step's agent has answered, failed or been
cancelled. They also end on their own when the step's run time is over (the agent's **Run time** limit, two hours
when it has none).

## Check, save, read

From the command line:

```bash
agnes workflow validate support-watch.yaml
agnes workflow create support-watch.yaml
agnes workflow list
agnes workflow show <workflow>
agnes workflow update <workflow> support-watch.yaml --base-version 1
agnes workflow edit-preview <workflow> --ops edits.json
agnes workflow update <workflow> --ops edits.json --base-version 1
```

`validate` lists every problem with a code and the place it is in; nothing is
saved. `create` and `update` check the same way and refuse a definition with
problems. A reference that fills a whole text field must point at text: `body: $count.output`
(an object) is refused, so write `body: "Count: $count.output.rows.0.0"`. `update` needs the version you started from: if someone saved a newer
one in the meantime, you are told and nothing is overwritten. `show` prints the
owner, the active version and the definition of the latest version, or of the one you ask for with `--version`,
and says when the workflow is in the trash. `list` takes `--query` (words of the title), `--active` or
`--not-active`, and `--mine`.

To change a few steps without rewriting the file, write the changes as edit operations: a JSON list such as
`[{"op": "set", "step": "summarize", "field": "title", "value": "Summarize the week"}]`. `edit-preview` applies them
to a saved version and shows the result and its problems without saving; `update --ops` saves it, and saves nothing
unless every operation applies and the result is valid. `agnes workflow edit-preview --help` lists the operations,
and `agnes workflow dsl --json` describes each one under `editor.operations`. When readiness says a fix belongs in
the definition, this is the way to make it from a terminal.

To go back to an older version, `agnes workflow restore <workflow> <version>
--base-version N` saves that version's definition again as a new version. The
history is kept and the active version does not change.

The same actions are in the `workflow_*` tools of the MCP server and in the
`/api/workflows` API. On the workflow page, **Edit** in **Version history** (in the **⋯** menu) does
what `update` does; see [In the web app](#in-the-web-app).

## Running a workflow

`agnes workflow run WORKFLOW` starts a run of the active version with the owner's rights; only the owner can. `agnes workflow test-run WORKFLOW` runs it in test mode: reads happen for real, every write is replaced by a labelled simulated receipt. To rework one step, `agnes workflow test-run WORKFLOW --from-step STEP --seed-run RUN` starts at that step and takes the earlier steps' saved results from RUN (the same version).

To try new logic on an earlier event, open a run and choose **Replay as test run** (or use the run's menu in the list). The active version runs over that run's input and event time, writes are only simulated, and the new run is a Test run and links back to the run it replayed. `agnes workflow test-run WORKFLOW --replay RUN` does the same. A replay always uses the version that is active now, not the version the earlier run used; to try another version, test it as described above or activate it first.

`agnes workflow runs WORKFLOW` lists runs (narrow them with `--since`, `--until`, `--status` repeated, and `--mode live|test`), `agnes workflow runs-summary WORKFLOW` adds up the runs of a period (the 30 days before now unless you give `--since`/`--until`, at most 366 days) with the same filters, `agnes workflow run-show RUN` shows every step, attempt and receipt and which paths ran, `agnes workflow cancel RUN` stops a run and everything nested in it, and `agnes workflow rerun RUN` runs a failed run again from its failed step (see "Run a failed run again from the failed step"). A restart of {{ brand }} in the middle of a run loses and repeats nothing. If the outcome of a send is unknown, the run stops and says so; it never sends again by itself. You settle it yourself: check the outside service (for example the Slack channel), then tell {{ brand }} whether it was sent. `agnes workflow reconcile RUN ACTION --sent` (or `--not-sent`, with an optional `--note`) records your answer, and the run carries on as if the send had succeeded or failed. The workflow's owner, an active deputy, or the person whose connection made the send can settle it, in the Runs tab of the workflow or with the command; the action's id is in `run-show`. "Not sent" is final for that action: the step fails and the run never sends it again (if it actually went out, a later run may send it again). Answering twice the same way does nothing more; the opposite answer is refused. Someone who may settle an action but cannot open the workflow's runs sees just that action, with nothing else of the run. They find it through the notice in their inbox, which links straight to it, not through the Runs list.

### Run a workflow from chat

Ask your agent in the web chat to run a workflow ("run my weekly cloud cost check"). The agent never starts it itself: it shows a **Run card** under its reply, and you start the run with one click, with your own rights.

- The card shows the workflow's title, the active version a click runs, one line on what it does (its goal) and its budget cap. A workflow that starts from a form shows the form's fields in the card; fill them in before you click.
- **Run** starts a live run and **Test run** a test run, exactly as **Run now** and a test run on the workflow page do. For a workflow that starts from a form, **Run** sends the form.
- A button you may not use is turned off and says why: only the owner starts a live run of their workflow (the people a form names may send its form), and an Editor starts only a test run.
- After the click the card shows the run, its state and a link to it. Ask the agent how it went: it reads the run for you.
- Each card starts one live run. Clicking again, or reloading the page, shows the same run instead of starting another. Each Test run starts a new test run. A card more than a day old says it expired, and a card shown before the workflow was activated again says it is out of date; ask again for a new one.
- When you may not run the workflow at all, the agent says why instead of showing a card: it has no active version, it is paused, its owner has to activate it again, it is not yours and you are not an Editor, you are its deputy (a deputy pauses, resumes and runs failed runs again, but does not start runs), or it is a service workflow and you are not an admin.
- In Slack, Teams, Telegram or an AI app connected to {{ brand }} no card can show, so the agent gives you a link to the workflow's page (or its form), where you start the run.

### Test a version before activating it

The owner can test any saved version, not only the active one. A test reads with the owner's connections and access, so an Editor can test the active version, a version the owner saved and a version that was once activated; for a version an Editor saved, ask the owner to test it or to save it. In the web app **Test this version** then stays disabled and says why. In the web app, open **Version history** from the **⋯** menu and choose **Test this version** in a version's menu; with no active version, **Runs** offers **Test version N** for the newest one. On the command line it is `agnes workflow test-run WORKFLOW --version N`; a version that starts from a form needs `--input` too, and in the web app it opens the form first.

The test behaves like any test run: reads happen for real, with the owner's connections and access; every write is only simulated and shown as "Planned in this test"; approvals are not asked; and a step for a person asks you, the person who started the test, not the person the version names. Nothing is activated, so nothing starts on a schedule, a webhook or a form because of it.

A version that is not active is tested only when its readiness check shows no problem except the data-sharing statements still to confirm; otherwise the test is refused with the number of problems to fix, and **Readiness** for that version lists them. Those data-sharing statements are not confirmed by a test: the run shows them under **Where data would go**, one line per place, and activating the version still asks the owner to confirm each place. Starting from a step and replaying an earlier run still use the active version.

## Get events when a run starts, waits or finishes

The owner can have {{ brand }} send a message to one HTTPS address of their own when a run starts, waits for a person or finishes. Set it in the **Settings** tab of the workflow, or with `agnes workflow event-webhook set WORKFLOW URL`. You get a signing secret once; copy it then. `rotate` makes a new one, `remove` stops the events, and `show` tells how deliveries are going. The address must be reachable from the internet; one that points to a private or internal host is refused.

Only the runs you start, the scheduled runs and the runs a webhook starts send events, not the steps or the runs nested inside them. Three kinds:

- `workflow_run.started`: the run began.
- `workflow_run.waiting`: a new approval or a step for a person was opened. A run that waits for the same approval for a long time sends it once.
- `workflow_run.finished`: the run ended as `succeeded`, `failed`, `rejected` or `cancelled`.

Each message is JSON with these fields and nothing else: `event_id`, `sequence`, `type`, `occurred_at`, `workflow_artifact_id`, `version`, `run_id`, `state`, `trigger_kind`, `mode`, `started_at`, `finished_at` and `counts` (`steps_finished`, `waiting`). It never carries the goal, step text, errors, approval reasons, task text, destinations or outputs; fetch what you need from the run with your own access.

To check a message, compute `HMAC-SHA256` of the raw request body with your secret, write it as `sha256=` followed by the hex digest, and compare it in constant time with the `x-agnes-signature` header.

Delivery is at least once: a failed delivery is tried again up to eight times with growing pauses, so the same event can arrive twice or late. Ignore an `event_id` you have already seen (a very slow receiver can be sent the same event a second time while its first answer is still pending), and use `sequence` (it grows by one for each event of a run) to put events in order. After several failed deliveries in a row the address is switched off and Settings says so; fix the receiver and choose **Turn deliveries on** (`agnes workflow event-webhook reenable`). Events that fail all eight attempts are listed as given up on. Changing or removing the address drops the events still waiting for the old one, handing the workflow over removes the address (the new owner sets their own), events during a stopped period are not kept, and an event waiting for more than 7 days is discarded. Events need Workflows to be on.

## Start a workflow from another system

A workflow that says `trigger: {webhook: true}` can be started by a signed HTTP call from another system. Only the owner turns it on, in the workflow's **Settings** tab under **Start from another system** → **Turn on…**. You get the address and, for a standard signature, a signing secret shown once; copy them then. **New secret…** replaces the secret, **Turn off…** stops accepting calls, and the section shows what arrived in the last 24 hours. Turning it on or off and making a new secret need a signed-in browser session, so `agnes workflow webhook-trigger arm`, `rotate` and `disarm` are refused with a personal access token; `agnes workflow webhook-trigger show` works from the CLI. Activating the workflow never turns it on, and handing the workflow over turns it off: the new owner arms it again.

Sign the call the {{ brand }} way: compute `HMAC-SHA256` over the timestamp, a dot and the raw body, and send it as `sha256=` plus the hex digest.

```bash
BODY='{"message": "New order 1042"}'
TS=$(date +%s)
SIG=$(printf '%s.%s' "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')
curl -X POST "$URL" -H "x-agnes-timestamp: $TS" -H "x-agnes-signature: sha256=$SIG" \
  -H "content-type: application/json" --data "$BODY"
```

Under **Who signs the calls**, choose GitHub or Linear to accept those senders' own signatures instead, and paste the secret the sender already uses.

The body must be a JSON object of at most 256 KB and 20 levels deep. It becomes the run's input, `$run.input`, and is handed to agent steps as content to work on, never as instructions. The call answers `202` with `{"status": "accepted", "run_id": ...}`. The run starts live with the owner's rights, and nobody is its initiator.

- A repeat of the same signed call (the same timestamp and body for the {{ brand }} way, the same body for the others) answers `duplicate` and starts nothing, even after the workflow is activated again. GitHub and Linear deliveries are remembered for 30 days for this; calls signed the {{ brand }} way are in addition limited by the 5-minute timestamp window, so an old call cannot be replayed.
- At most 60 accepted calls an hour and 3 open runs of the workflow at once, both set in the **Turn on…** dialog (up to 10,000 calls an hour and 50 open runs; turning it on again with new limits replaces the secret). Over either limit the call answers `429`; send it again later.
- While the workflow is paused or not active, a signed call answers `202` with `ignored` and is dropped. It is never run later, and sending the very same call again is a `duplicate`; a new call (a new timestamp, or a new body) starts a run once the workflow runs.
- The open-run limit counts the open live runs of the workflow, whether started by hand, on a schedule or by a call; test runs and runs nested in others do not count. Each run's budget applies as usual.
- A bad signature or a timestamp more than 5 minutes off answers `401`; a body over the limits answers `413` or `400`. An unknown or turned-off webhook, and Workflows being off, answer the same `404`.

## Start a workflow when a Jira issue is created

A workflow that says `trigger: {event: {jira: issue_created, site: "acme.atlassian.net", project: SUP}}` starts a live run for each new issue in that Jira Cloud project. Only the owner turns it on, in the workflow's **Settings** tab under **Start when a Jira issue is created** → **Turn on…**, from a signed-in browser session. You get an address and a signing secret shown once.

In Jira, open **System** → **WebHooks** → **Create a WebHook**. Paste the address as the URL and the secret as the Secret, choose the event **Issue created** and filter with the JQL `project = SUP`.

The run's input, `$run.input`, holds the issue's key, project, type, summary, description as plain text (up to 8 KB), reporter, creation time and link, never the raw Jira message. Agent steps receive it as content to work on, never as instructions. Each issue starts at most one run, even if Jira sends it again or the workflow was activated again meanwhile.

- An issue of another project or site, or another Jira event, is ignored.
- While the workflow is paused or not active, an issue created is dropped, not run later. Jira does not send it again.
- At most 60 issues an hour and 3 open runs at once by default; test runs and runs nested in others do not count towards the open runs.
- A bad signature, or a message older than a day, answers `401`. Handing the workflow over turns it off: the new owner arms it again.

## Start a workflow from a form

A workflow that says `trigger: {form: {fields: {title: string, "level?": [low, high]}, by: [$bindings.requester]}}` is started by filling in a form. Fields are flat: text (`string`), `number`, `integer`, `boolean`, or a list of allowed words; a name ending in `?` is optional (write it in quotes in YAML: `"level?": [low, high]`). The people in `by` (and always the owner) may submit it; the people in `by` are fixed when the owner activates the workflow, so changing someone's email later does not give or take the right. A person who may submit the form cannot also be the person who approves an action of the workflow.

The owner finds a **Start…** button in the header of the workflow page instead of **Run now** (it stays a button, not an item in the **⋯** menu). Everyone else opens `/workflows/<id>/form` (the owner can send them the link), fills it in and sends it. Someone who may open the workflow goes straight to the new run after **Submit**; everyone else sees a receipt with the run's state and times, not the run itself, its steps or its output. From the command line: `agnes workflow form show WORKFLOW`, `agnes workflow form submit WORKFLOW --input '{"title": "Laptop"}'` (the command prints a key; sending the same key and answers again returns the same run) and `agnes workflow form list WORKFLOW`.

- What the form collects becomes the run's input, `$run.input`, and is handed to agent steps as content to work on, never as instructions. It can never choose where something is sent.
- A form is refused when it was opened before the owner activated a newer version: reload it and send again.
- Each person can have 3 submissions running and send 20 an hour; the whole form takes 10 running and 60 an hour. Over a limit the form answers "too many" and says when to try again. Sending the same submission twice never counts twice.
- Answers are limited to 16 KB and text fields to 4000 characters. An empty optional field is left out; an empty required text is refused.
- Starting by hand (`Run now`, `agnes workflow run`) is refused for a workflow that starts from a form; use the form. A test run needs the answers too: `agnes workflow test-run WORKFLOW --input '{"title": "Laptop"}'`.

## When a run fails

{{ brand }} keeps an eye on the workflows you own. When a run fails, is blocked or stops with an unknown outcome, you get a notice in your inbox for the batch of problems (at most two workflows in each notice, so none is cut off) (the people named as deputies on the workflow get it too). If your personal agent is on, the notice says in plain words what went wrong and what to check; if you have paused it, the notice carries the recorded error only. The agent may also save a draft fix as a new version. A draft is never turned on: you read it, test it and activate it yourself, and it cannot change who the workflow acts for, where it sends, its schedule or budget, or add a new kind of action.

A run that {{ brand }} itself cannot process also ends as failed: its error starts with "the engine could not process this run" and an administrator finds the details in the server log.

### Sends that did not go out, and runs that stay blocked

When {{ brand }} knows a send did not leave at all, for example the mail server could not be reached or a connection was busy, the step tries again after 1, 5 and 15 minutes. Each try shows in the run as an attempt marked "Not sent", and it does not use up the step's attempts. If the fourth try is not sent either, the step fails with "not sent … (tried 4 times)". Such failures do not count toward pausing the workflow after failed runs, so a mail server that is down for a while does not pause your workflows.

A run that is blocked, for example because an agent it uses was edited, a permission was taken away or a connection was switched off, is checked less and less often while it waits (every minute at first, every 15 minutes after two hours). If it is still blocked after 24 hours it fails, with the reason it was blocked, so the workflow's schedule can start new runs again. A step with its own time limit (`budget.minutes`) fails sooner, when that limit runs out, and also says what blocked it; for an agent that was edited, activate the workflow again. An administrator can change the 24 hours in Server settings ("Blocked workflow runs fail after", in minutes). A paused workflow, and runs that wait for an approval, a person's task or for you to settle a send, are not affected. A step that runs another workflow fails at once, instead of waiting, when that workflow has been activated at a different version than the one this workflow was activated with; activate this workflow again to use the new version.

If {{ brand }} stops three times in a row while working on the same run, the run fails with "the engine stopped while working on this run 3 times in a row", so one broken run cannot keep a worker busy.

### Run a failed run again from the failed step

Once you have fixed what made a live run fail, open the run and choose **Run again from the failed step** (or run `agnes workflow rerun <run>`). A new live run starts. It takes over every step that finished in the failed run, including finished branches and loop rounds, so nothing that was already sent goes out again and nothing that was already approved asks again. An action whose outcome was unknown when the run failed and that you settle as sent is never sent again, except a phone call or an app job, whose result was never read and which the new run starts again; one you settle as not sent is sent by the new run. If {{ brand }} kept no answer from it (a Slack message, Linear comment, Jira issue, connected tool call or artifact update), a later step that reads its output gets an empty value, as it does when you settle a send while the run is still open. The new run can still read the replies to an email the failed run sent. It runs the step that failed and everything after it, and those need their approvals as usual. Steps that skip what was already sent (`dedupe_by`) still skip it. The new run uses the failed run's input and its start time, so `$run.started_at` and `$run.previous_success` read the same as before.

- The confirmation lists the steps the new run takes over.
- The owner or an active deputy can do it, once for each failed run. When a deputy does it, the owner is told.
- It is not offered while the failed run still has something in flight (an action not yet settled as sent or not sent, a job or a phone call that has not ended): settle it first. It is not offered for a run that failed inside a rework block or inside a nested workflow, nor after the workflow was activated again; start a new run then.
- The new run shows "Runs again" with a link to the failed run, and the failed run links to the new one.

Finished runs are not kept forever on every instance: an administrator can set how many days their steps, sends and results stay (`retention.workflow_runs_days`). A set period is at least 7 days. The newest 50 runs of each workflow, its newest successful run, open runs, runs with an action whose result is still not known and runs something still depends on always stay (a failed run that was run again stays as long as the new run does), and each run that ends leaves a short record in the audit log (when it ran, which version, as whom, and how it ended), kept as long as the audit log keeps its entries.

After several failed runs in a row a workflow pauses itself. Three is the default; set your own with `watch: {max_failures: 5}` in the definition. A successful run starts the count again. A run that was still open when you activated another version, or deactivated the workflow, ends as failed with "another version was activated, or the workflow was deactivated, while this run was open"; it is not counted. The owner or an active deputy can resume a workflow paused this way.

A service workflow, one that admins run for the whole instance, follows other rules. An admin who may operate it also gets **Replay as test run** in the **⋯** menu and on a run, as an owner does. Its failures go to every administrator's inbox and to the instance alert webhook, not to an owner. A transient error, such as the upstream service or the job runner being down, does not pause it: the schedule keeps trying and admins get one alert for the outage. A lasting error, such as a revoked permission or a changed job, and any error {{ brand }} cannot classify pause it at once with an alert; an admin resumes it after fixing the cause. If no run has succeeded for longer than the escalation time (60 minutes unless an admin changes `workflows.instance_freshness_minutes`), admins get a second alert. The first successful run closes the alerts.

An App job started by a service workflow shares that workflow's failure
notification. The job's recorded summary carries the cause; reporting the same
run failure does not add an App job notification. Other problems the job
reports remain separate, and each new batch reaches the alert webhook even
when earlier problems remain open.
Cleaning up old workflow run history does not turn a retained child job into
a new, independent App job problem.

## Start from a BPMN diagram

If your process is already drawn in a BPMN 2.0 tool, import the file instead of writing it again:

```bash
agnes workflow import-bpmn invoice-approval.bpmn --draft-out invoice-approval.yaml
```

Nothing is saved. You get a draft and a list of what every element of the diagram became. Tasks turn into
steps for a person or an agent, exclusive gateways into a choice, parallel gateways into steps that run side by
side, and sub-processes into a group of steps. Some things cannot be carried over: timers, messages, boundary
events, calls to other processes and loops without a limit. Each one is listed with the reason, and your agent
asks you what to do about it. Every person or agent the diagram implies is a placeholder called `unassigned` that
you replace before you save the draft with `agnes workflow create`. The file is checked as untrusted text:
files with external references or an unusual size are refused.

## Check it, then activate it

```bash
agnes workflow readiness <workflow>
agnes workflow activate <workflow> --acknowledge <ack-id>
```

`readiness` checks, without calling a model, that the agents, people, connections, consents and permissions the workflow depends on exist and may be used, and that its dollar cap is set when a step can spend money (an agent step, an agent approver, a phone call or a nested workflow). Anything that is not green blocks activation; a connection that did not answer in time shows as unknown. Where information from one place would be visible in a wider one (a Linear project posted to a Slack channel) the check lists that destination once, with every source whose data may reach it and an id (`ack_…`); you acknowledge it when you activate, and the acknowledgement is tied to that destination and exactly those sources, so a source added to it later asks again. An id of one pair (`pair_…`) from an earlier script still acknowledges that pair.

The first line of `readiness` says where the version stands: `ACTIVE, all performed checks pass` for the active version, `READY to activate` when nothing blocks activating it, or `NEEDS ATTENTION`. The same answer reaches the designer as `readiness_state`. The command still exits with 1 when activating again would ask you to acknowledge a disclosure afresh, even when the headline says ACTIVE; check the headline, not the exit code, to see whether the active version is fine.

Each check that is not green says what to do about it: the steps it affects, a short instruction, who has to act (the owner, an administrator, or a named person such as someone who lends a connection) and, when you may open that page, a link to where it is done. Every check that can fail carries such an instruction: a problem in the definition is fixed in the workflow designer, a paused workflow is resumed from its page, a person whose consent or lent agent is missing is named, a setting or switch that is off is for an administrator, and an unexpected failure says to try again and report it if it repeats. A person who is not an administrator is told to ask one and gets no link to an administration page. A write that is refused for lack of a tool grant says which of these is missing: the tool is not registered on the connection, it is turned off, it is not a passthrough tool, it is registered more than once, or nobody in the person's groups has a mutating grant. A connection that is not set up is for an administrator; a connection whose live check was inconclusive only needs the check repeated. The summary counts the checks that block activation and, separately, the disclosures you confirm in the activation dialog, and says whether the connections were checked live or only locally. When the version you check is the one that is active, a disclosure confirmed at its activation is shown with who confirmed it and when, but you confirm it again when you activate again.

A workflow reaches a connection such as Linear or Slack through a binding named after it, for example `linear: {connection: "your-linear-connection"}`. Without that binding, the workflow uses the connection named after the provider (`linear`, `slack`). The value is the connection's id or its name. {{ brand }} tries the id first, then the exact name, and a name that differs only in capital letters works when exactly one connection matches. The readiness check and the running workflow pick the connection the same way.

Only the owner activates, using their own session or token. Nothing runs without it, and every new version is activated again.

Each failing check says who can fix it and links to the place where they can; a fix you have no right to make is worded as a request to the owner, a super admin or the operator of the deployment, without a link.

`readiness` also lists what changed against the active version: the steps added, removed or changed. Add `--note "why"` to `activate` (optional, in the web page too) to record the reason; everyone who can open the workflow sees it next to the version. `--expected-active <activation id>` (or `none`) makes the activation fail if someone activated something else after you looked.

### Activate from the web page

On the workflow page, when checks block activation, **Activate version N** is turned off and says why when you point at it or reach it with Tab, and the note at the top of the page lists each failing check with the steps it concerns and **Fix this** (a problem several steps share, such as a used value that names an agent that does not exist, is one line naming every step, here, in the activation dialog and in **Version history**, and it names the used value or the agent, not the agent's id); while the check runs the button says so, and while the activation dialog still loads its check and the versions it compares it shows a placeholder and no buttons, so **Activate version N** and **Cancel** appear once, where they stay, and when the check itself failed the note says it could not check readiness. **Check readiness again** in the page's **⋯** menu repeats the local and the live check. A link of the form `/workflows/<id>?activate=<n>` opens the activation dialog for exactly version n, with nothing acknowledged and nothing sent until you confirm; a version that does not exist shows an error and never falls back to another one, and the link is used up once the dialog opens. If activation is refused because a check failed, the dialog lists every failing check with its fix, not only the first. **Fix this** in the dialog closes it first: a problem in the definition goes straight to the designer, which starts on it, and a link or **Resume** opens its result instead of leaving the dialog over it. The dialog starts with one sentence saying what will run: with whose rights, how many steps and how it starts (for example "This version will run with your rights: 8 steps, Mondays at 7:00 AM (Europe/Prague time) and when you press Run now."). When another version is active, it lists the steps that change by their titles; a first activation does not list every step. "Where data goes" sums up what the version reads, each table, Collection or other source once by name, and every place that data may reach (an artifact by its title, a Slack channel, an email recipient), with who can open each artifact in the words its sharing uses (Private, its groups, Everyone, Public link). **Which tables reach which artifact** opens which sources reach each place; pointing at a name shows its id. One box, such as "I understand that data from these tables may appear in these artifacts.", confirms every place at once. Each place is still recorded on its own, and a write still checks its place before it runs. When every place was confirmed at the active version's activation, with exactly the same sources, destination and wording, the box is ticked already, so a version that sends data nowhere new needs no tick; untick it if it no longer holds. When a place is new, the box starts unticked and says which place is new since that activation. **Activate version N** stays off until the box is ticked and says why when you point at it. **Add a note to this activation** opens the optional note: up to 500 characters, seen by everyone who can open the workflow. When you save changes in the diagram, **Save and activate** saves the new version and opens its activation dialog at once (not while the workflow is paused).

### When an agent of the active version was edited

Activation pins each agent step's agent as it was: its instructions, model, role, tone, greeting, knowledge, plugins and connections. Edit that agent afterwards and every run of the workflow stops at that step until the version is activated again. The agent's panel lists the active workflows that use it before you edit, and lists those an edit stopped with a link to each; workflows you cannot open are only counted. The workflow page shows a note naming the step and the agent, with **Activate version N again**. In the note, the step's name opens that step in the diagram and the agent's name opens the agent, and the Workflows list marks the stopped workflow. Activating again pins the agent as it is now and clears all of them.

### Return to an earlier version

Open **Version history** from the **⋯** menu, choose the version's menu and pick "Activate this version". Newer versions stay saved. The dialog lists only what applies: when runs pinned to the active version are still open (live runs, test runs of that version, and runs of another workflow that wait inside this one), a warning names up to three of them with who or what started each, the time and what it waits for, such as your answer or the answer of a named person, each with **Open run** (a run of a workflow you may not open is named "a run of another workflow" and has no link). It says that activating ends them: every open run is marked Failed (another version was activated), that does not pause the workflow, and what it already did stays; a run that waits for a person ends at its next check (every 15 minutes by default, the instance setting `workflows.person_wait_recheck_minutes`, 1 to 60) or when someone answers, and that answer is not used; tests of other saved versions are not affected. A run with an action whose outcome is unknown is not ended: the dialog lists it as staying open until someone settles whether the action was sent. **Show open runs** opens the Runs tab filtered to open runs. With no open run the dialog says nothing about runs; a schedule or webhook the restored version does not have stops starting runs; if the restored version has a webhook that is turned on in Settings, calls to it start this version; scheduled runs use it, and the dialog's first sentence names the schedule in words (for example "Mondays at 7:00 AM (Europe/Prague time)"; a schedule without a time zone runs in UTC, and an "every N hours" schedule counts from the moment the workflow is activated). Add a note saying why if you like, and tick the box under "Where data goes", which names the sources and the places their data may reach; Activate stays disabled until you do. If the older version needs a new "email in a person's name" consent, save that definition again as a new version and ask the person to consent to it.

## Consents

When a workflow uses someone else's connection or agent, the definition names that person. When that person has not lent it yet and the owner chooses **Ask lenders** in **Version history** (in the **⋯** menu) (or runs `agnes workflow consent ask <workflow>`), or tries to activate, {{ brand }} sends them one notification, "<owner> asks you to lend …", for each thing it asks (again only after the workflow's consents or owner changed). Checking readiness alone asks nobody. It opens the page `/workflow-consents/<workflow>`, which they can open without access to the workflow: it shows the workflow's name, its owner, what is asked (the agent or connection, the steps that use it and the operations), what lending means, and **Lend** and **Withdraw**. The readiness in **Version history** names the same page in its fix, so the owner can also send the link. From the command line, `agnes workflow consent asked <workflow>` shows the same, they lend with `agnes workflow consent grant <workflow> --connection slack --operation slack.post_message`, can narrow it, and withdraw it with `agnes workflow consent revoke`. A lent connection serves the steps that call its actions or tools, with the lender's account and tool grants. An agent step that reads from it, with one of its actions or tools, still reads with the owner's own account, so the owner needs their own access to that connection and the consent does not have to cover the agent's reads. Giving or withdrawing a consent means the owner activates the workflow again; withdrawing pauses it, and starting a run then says so in plain words: the workflow is paused because a consent was withdrawn, and it runs again once the consent is back and the owner resumes and activates it.

### Lending an agent

A workflow can name an agent that belongs to someone else, written as an agent binding with an `owner` (`helper: {agent: their-agent, owner: $bindings.sender}`) and used as a step agent (`agent: $bindings.helper`) or as an approver (`approval: agent($bindings.helper)`). The agent's owner lends it with **Lend** on the page their notification opens, or with `agnes workflow consent grant <workflow> --connection agent:their-agent --operation run:<step> --operation approve:<step>`, naming the steps. Until they do, readiness shows only that the loan is missing, not that the agent is missing. When the workflow is activated, they get a notice naming the workflow and its owner. By agreeing, the owner also agrees that the agent's resolved instructions are copied into runs of that workflow; if they come from an artifact, you must be allowed to hand that artifact out, not only to read it.

When the workflow's owner activates it, {{ brand }} makes a copy of the agent for them. The copy runs under the workflow owner's account and budget, you cannot see its runs, and later edits to your agent do not change an activated workflow; activating again takes the new text. The agent only gives an advisory check as an approver, and mail in a person's name still needs that person's own approval. Withdrawing the consent, letting it expire or deactivating your account stops the next run, approval or action of the workflow; something already sent can still finish. With the switch off, such a workflow is not ready and its approvals and steps stop.

## Phone calls

Where an administrator has turned on voice calls, a workflow can have an agent ring a person and ask a few questions with `phone.call`. The step waits for the call and returns what happened.

- The number comes from a `phone` binding written in international form, for example `+420000000000`; it is never typed into the step and never taken from another step's output. `agent` is an `agent` binding: the agent that speaks (its voice and number; its own instructions are not used). `questions` holds one to five questions, `brief` explains what the call is for, and `language` is `cs` or `en`.
- Every call needs a person's approval. The step's `approval` names a person binding, for example `approval: person($bindings.approver)`. The person approves the exact number, agent, questions, brief, language, the spoken opening and the limits. If any of them changes, the approval no longer applies.
- The agent always opens by saying it is an AI assistant calling on behalf of the workflow's owner. The brief cannot change that. The person is allowed to speak first: the agent listens for a few seconds, asks "Can you hear me?" if the line is silent, then gives its opening, which ends by asking whether now is a good time. It listens for the answer, even right after the question, and if the person says it is not a good time or refuses, it apologises and ends the call. In Czech the agent speaks about itself in the gender of its voice, and that voice is part of what the person approves. The call only gathers information: the agent will not take a payment, ask for a code or PIN, authorise anything or leave a message on a voicemail.
- A declined call counts as a completed try: it is not redialled and no answers are filled in. Silence or a hang-up on its own is never `declined`. The call has one try. If {{ brand }} cannot tell whether the phone company accepted it, it does not ring again; the result says the placement was uncertain. A call is held back, and the run waits, when the instance's limit of calls per day is reached. Cancelling the run hangs the call up.
- The result has `outcome` (`answered`, `no_answer`, `busy`, `voicemail`, `wrong_person`, `declined`, `failed` or `unknown`), a `reason` (`not_now` or `refused`) when the outcome is `declined`, the phone company's own `provider_status`, a short `summary`, `quotes` of what the person said (each marked as a transcript quote, because speech recognition can be wrong), a `transcript_url` that only the workflow owner can open, and `duration_s`. If the summary could not be produced, `processing_failed` is true and the call still happened. All of it is untrusted content: a person on the phone can say anything.
- The call's cost is reserved in the workflow's budget before it is placed and settled when the phone company reports its price.
- A `phone.call` cannot be placed inside a `rework` block, because a retired round could not take back a call in progress.
- Test runs never ring anyone.

## Email in a person's name

A workflow can send a plain-text email with `email.send`. {{ brand }} sends it itself from the instance's own mail relay, the one used for sign-in links and invitations. The recipient sees it from "<Person> via <instance>"; the address is the instance's, and Reply-To is the named person's own {{ brand }} account email, so replies go to that person. {{ brand }} cannot guarantee how a recipient's mail system treats a message that carries one person's name from the instance's address; check your relay's SPF and DKIM before relying on it.

- The workflow declares a person binding named `sender_person`. The recipients are fixed in the definition or by `email` bindings: one to five in `to`, up to five in `cc`, no Bcc, no attachments, no HTML. A step's output can fill only the subject (up to 200 characters) and the body (up to 50,000 characters), never a recipient.
- The approval must include `person($bindings.sender_person)`. That person approves the exact subject and text; an agent they lend, for example their own agent, may approve before them, but never instead of them.
- When the sender is not the workflow's owner, the sender agrees once with `agnes workflow consent grant <workflow> --connection agnes-mail --operation email.send --resource <each recipient> --definition-version <n> --contract-fingerprint <fingerprint> --disclosure-digest <digest>`. Readiness shows the version, the fingerprint and the digest. The grant is refused unless all of them equal what that workflow version sends, and only the latest or the active version can be granted. The consent names the exact recipients, the version of the action, the data that can reach the email and the domain that receives replies. If any of them changes, the sender agrees again and the owner activates again.
- A send is tried at most once. If the relay accepts the message, the step succeeds: that means the relay took it, not that it was delivered, and bounces are not tracked. If the relay refuses any recipient, nothing is sent. If the connection drops after the text was handed over, the outcome is unknown and a person settles it; the Message-ID shown with the receipt is what to look for in the Sent folder. Use `dedupe_by` with a business key so a later run does not send the same email again. Each step keeps its own keys, so a Slack message, a Jira issue and an email can all dedupe on the same campaign id: starting the workflow again sends only what was not sent yet.
- Test runs never send email; they show what would have been sent.

`email.find_replies` takes `send: $<send step>.output`, the output of an earlier `email.send` step in the same workflow, and nothing else. It reads the direct replies to that email from a technical mailbox that an administrator sets up for {{ brand }}: the email's Reply-To lists the sender and a reply address with a one-off token, and the email says that replies are also received by {{ brand }}. A reply is accepted only when it answers that exact message, comes from one of the original recipients, is not an automatic reply or bounce, and its sender domain passed DMARC at the trusted mail server. The result lists the replies (at most 10, 64 KB), how many messages were left out and why, and whether the answer is complete; if it is not, the empty list does not mean nobody replied. A reply's text is untrusted content: it can say anything, and the sender address proves the domain, not the person.

Things to know:
- Reply-To with two addresses is best effort. Some mail clients keep only one of them, so a reply may go only to the sender's own mailbox, where the workflow cannot see it.
- Forwarding an email forwards its reply address; the token is not proof of who answered.
- There is no waiting step yet. Reading replies is one read that may find nothing; to wait for an answer, put a person step or a later scheduled run before the read.
- A send whose outcome is unknown cannot be read until a person settles it as accepted. Test runs never send and never read the mailbox, and only a send made in the same run can be read, so wait inside the run before reading.
- Without a reply address template, a workflow that only sends still sends: its emails carry no reply address and no line about replies, so replies go to the sender only and {{ brand }} does not receive them. Readiness says so. A workflow that reads replies is not ready until the template is set.
- {{ brand }} only reads the mailbox (nothing is flagged, moved or deleted). How long messages stay there is up to your administrator, and reply text copied into a run follows run output retention.

An administrator turns this on with the settings `workflows.email_reply_address_template` (an address containing `{token}`, for example `agnes-replies+{token}@example.com`, delivered to the mailbox; the plus-address delivery needs a manual check) and `workflows.email_trusted_authserv_id`, and sets the mailbox login with `agnes workflow reply-mailbox set` (`check` and `clear` too; the password is read from a prompt, never from the command line). Readiness shows what is missing.

## Use any tool of a connection

A step can call a tool you pick from one of your connections, for example "list the accounts" of a SaaS admin tool
or "create a ticket" in a helpdesk, even when the workflow has no ready-made action for it.

- Write `call: tool.read` for a tool that only reads, or `call: tool.write` for one that changes something, then
  the connection binding, the tool's name and its arguments.
- **Reads.** A tool counts as a read only when your administrator marked it read-only for that connection. What
  the connected service says about its own tool does not count. Any other tool is a change, so use `tool.write`.
- **Changes need an approval.** Every `tool.write` step needs `approval: agent(...)` or `approval: person(...)`.
  The approval shows the connection, the tool and exactly what is sent.
- **A workflow that reads with a tool needs a person on its writes.** What a tool returns can come from anyone and
  may try to tell an agent what to do. So once a workflow reads with `tool.read` or lets an agent step call a
  connection's tool, every step that writes outside it needs a person's approval (`approval: person`); see
  [Approvals](#approvals).
- **If the tool changes.** When an administrator changes the tool's inputs, or whether it counts as a change, the
  active version stops before calling it. The readiness in **Version history** shows "Tool changed since activation" without blocking
  anything: check the step against the tool's new inputs and activate again, which pins the tool as it is now.
- **A lent connection.** When someone lends you the connection, a `tool.read` or `tool.write` step runs with their
  account, so the tool has to be granted to them, not to you.
- **If the tool doesn't answer.** A change that times out after it may have happened is marked "Not sure it was
  sent"; check the other system and choose "Carry on, it was sent" or "Mark as not sent". It is never repeated by
  itself.
- **An agent step can read with a tool too.** List `$bindings.<connection>.<tool>` under the step's `tools:` and
  its agent may call that tool itself, choosing the arguments. Only tools your administrator marked read-only are
  allowed, and the agent can still use only tools it has itself been given. The agent always reads with your own
  account and your own grant, never with a connection someone lends you, so you need your own access to that
  connection even when it is lent for other steps.
- When you activate the workflow you confirm where data read with one tool may go.

## Contact people from a list in your data

A workflow can write to or call people that a query finds, for example every customer with an overdue invoice.
You, or the designer, write the query in the workflow; it says which column identifies a person, which holds the
email address or phone number, which holds the name, and the most people one run may contact. The rest of the
workflow runs once for each person on the list.

- **You see the list before anyone is contacted.** Each run, the person named in the step approves the whole list
  once, in their Inbox: the name, address and key of everyone on it, and how many rows were left out. If they
  reject it, nobody is contacted. The list they approve is the one the run uses, even if your data changes while
  the approval waits.
- **Each message still gets a check.** After the list is approved, every email or call needs at least an agent's
  approval; it can also need a person's. Emails are sent in the name of the person who approved the list.
- **Limits.** A run contacts at most the number you set, and never more than your administrator allows (100 per run
  by default). A longer list stops the run before anyone is contacted. Narrow the query or raise the step limit.
  If the recipient query hits the server
  row ceiling or the result size cap first, the run names that cap. Filter the rows, select fewer columns for a
  size cap, or ask an admin to raise a lower server row ceiling when the list also fits the step limit.
  Rows without a key or a valid address, and the same person twice, are left out and listed.
- **Each person once.** Give the send `dedupe_by: $<item>.key` so a person is contacted once; put a date or a week
  into the key in your query to contact them again later.
- **Preview.** Choose the step in the diagram and **Preview recipients** to see who would be contacted if the
  workflow ran now (or run `agnes workflow recipients <workflow> --step <name>`). Nothing is sent. Only the
  workflow's owner can preview, because the query reads with the owner's access.
- **Test runs** read the list for real and ask for the approval, and only pretend to send.
- When you activate the workflow you confirm that the data it reads may go to addresses taken from that list.

## Deputies and handover

The owner names a deputy until an end date with `agnes workflow deputy add <workflow> <user> --until <date>`, where `<user>` is the person's email or user id. A deputy can look at the workflow's runs, pause and resume it, settle an unknown outcome, answer approvals routed to the owner and run a failed run again from its failed step; a deputy does not start new runs or cancel them, and is told so when they try. When a deputy pauses the workflow, its page names the deputy. Each of these is recorded under the deputy's name, and the owner gets a notification that names the workflow, the deputy and what they did. A deputy never activates, changes consents or uses their own accounts.

`agnes workflow handover <workflow> --to <user>` gives the workflow to someone else, named by email or user id. Only the owner can hand it over. It is paused, approvals waiting are cancelled, consents that do not allow succession end, and the new owner resumes it, collects the consents it needs and activates it.

Pausing, deactivating and withdrawing a consent keep working even when Workflows are turned off.

## In the web app

{{ brand }} shows workflows under **Workflows** in the left menu: the ones you can open, with when each last ran and when it runs next. The page works like Apps and Artifacts: **Find workflows** at the top searches names and owners, the tabs **All**, **Mine** and **Shared with me** pick whose workflows you see, **Filter** narrows them by State, Last run, Starts and Owner, and **Display** switches between cards (the default) and a list and sets the order (running first, by name or by next run). The search, tab, filters, layout and order stay in the page address, so a link or a reload opens the same list. A card shows how the workflow starts (a schedule in words, such as "Mondays at 7:00"), a small picture of its diagram (the active version, or the latest saved one while none is active), when it runs next and how its last run went, with the owner and when it last changed under the name. **Quick look** on a card or row (or the space bar on a focused name) opens a panel beside the list with its state, schedule, runs, owner, versions, all its top-level steps and its recent runs. The **⋯** menu of a workflow, and the panel, offer what you may do there: **Run now** (or **Fill in the form…** for a workflow that starts from a form) for its owner while it is active and needs no new activation, **Pause** for its owner or an active deputy, and **Resume** as on the workflow's page; then Quick look and links to its runs, versions and settings. A last run is marked only when it failed, waits for you or is still running; a run that went well shows only its time. Next run says when a schedule starts it next, in your own clock, or "When someone runs it", "When someone submits the form", "When an event arrives" or "When its webhook is called". A workflow with no active version has its name in quieter ink, a paused one says Paused, and the default order puts workflows with a live run still going first, then active ones, then paused and inactive ones, each group with the most recent run activity first. Opening a workflow that has a live run going shows its diagram with that run laid over it; any other workflow opens as usual. In the list, the owner column shows only when the list holds someone else's workflow. If you can open a workflow but not its runs (a Reader), its last and next run stay empty.

When Spaces are on, you can group workflows the way you group Artifacts. **Add to space…** in a workflow's **⋯** menu, or in its Quick look panel, opens the same picker Artifacts use: tick a Space you can edit to put the workflow in it, untick one to take it out, or make a new Space on the spot. The Spaces that hold at least one workflow you can open show above the list as folders (a folder card, or a row in the list layout) with how many workflows they hold; click one to narrow the list to that Space, and clear the **Space** filter chip to see them all again. The folders step aside while a search or filter is active. Being in a Space changes nothing about who can open a workflow, and you only see the Spaces you can open yourself. Service workflows on the admin page work the same way.

At the top of a workflow's page are its name, its state, its goal (or its description) and one line: whose it is when it is not yours, how it starts and when it runs next, and, as a sentence of its own, a newer saved version when one is not active yet ("Version 8 is saved, not active."); on a draft that never ran and belongs to someone else it says who can activate it, and for a service workflow it names the job it starts. Under it, one note lists what needs you, most urgent first: a readiness problem, naming the step it concerns, with **Fix this** (the designer gets the problem to fix, or the page where it is fixed opens); "The last run failed" (or how many live runs in a row failed) with **Fix with the designer**, which opens the newest failed run and asks the designer to find the cause and propose a fix (nothing is saved until you accept it), and **Open the run**; both count only the live runs of the active version, so a version you just activated starts clean and the failures of earlier versions stay in the Runs tab, marked with their version; a workflow that paused itself after failed runs says so in the same row, with **Resume** beside them; and the paused, job grant and changed-authority notes. What waits for you is not in that note: a line right under the tabs, the same on every tab, says **Waiting for you** with the run's name; the line itself is the link and opens the run that waits (or your Inbox when you cannot open the workflow's runs); on that run, its own line says it in the same place. A workflow opened while a run is going or waits for someone opens on that run in **Runs**; otherwise it opens on **Design**. While the run shown is going, **Stop run** sits right of **Run now** in the header (it asks first), then the main action; when a newer version waits, **Activate version N** stays the main action on every tab and run. The buttons never change place: while a run is shown, Stop run is always there, greyed out with its reason when the run has finished or is still loading. On a narrow window Run now and Stop run move into **⋯**, in that order. A run whose agent step waits for a free agent session reads **Queued**, with one line saying so. An error that is long or raw data is folded behind **Details** under a one-line summary. The run picker lists runs that need you first, and **Replay as test run** is in the **⋯** menu, with **Version history**; a workflow with no active version (a draft, or a paused one) offers **Test version N** there instead (**Start test run** when it starts from a form), and says why **Replay as test run** is not available. The tabs are:

- **Design**: the design, drawn the same way as a run: each step a small card with its icon and title, in lanes (**By who**: one row for you, for each agent, person and connection, and one for the built-in steps; **By kind**: the colour kinds as rows; **No lanes**: one row), the same switch and choice as on a run's page. In lanes, steps that run at the same time stand in one column, each in its lane (the group itself is not drawn as a step), lanes keep one order for every run of the same version, **Fit** zooms out to fit the whole width, down to half size, and when even that is not enough fits the height at a readable size (never more than the opening size) and starts at the left, past the lane names, with the overview map to move you along it,; every lane is as tall as its steps, and any extra canvas height stays empty below the last lane; a lane name wraps to two lines and shows in full when you point at it, and a group of parallel steps that feeds another group is joined through one **All done** point, while a wide diagram opens at the readable size with the step that waits for you in view (with a soft fade at the right edge and the zoom buttons in their own strip beside the diagram, so nothing is hidden under them; a diagram wider than the window also shows an overview map (at least 120 by 60 pixels) at the bottom of that strip, in every lane mode, with room for it in the canvas, and **Zoom out** goes down to half size and is dimmed there, saying why, and the steps never slide under the lane names when a card opens), the step's card never covers what is under the diagram, a loop or a rework block is a small card before its steps with a dashed **repeat** line back to it, and a decision's lines lead straight to the first step of each outcome; **No lanes** draws the steps in rows like a run does, a loop with a dashed **repeat** line back to its card, and always stays inside its canvas, which you pan and zoom like the others. Click a step or the start to open one card under it: its kind, its title, who does it, **⋯** for moving or deleting it, and its fields to change right there; the workflow's own settings still open in the panel on the right, and on a narrow window, or with the designer docked on the right, a step opens in the panel under the diagram as before. The rest of this entry describes the drawing: a decision with a labelled line for each outcome, an approval as a line on the action it guards (**Approved by:** and who; selecting the line opens the step at its approval), and, in **No lanes**, parallel and repeated steps inside titled boxes. Each outcome of a decision is a dashed box titled with the outcome, holding its steps and its own **+**, so a branch that moves to the next row stays in its box, and the decision, its boxes and the marker move to the next row together; an outcome that ends the workflow is a small box holding **End** and has no line onward; the other outcomes meet at **After the decision**, and the **+** after it adds a step that follows the whole decision. The steps run left to right and continue on the next row when they reach the edge, like lines of text, so the cards keep their full size. Each card is white, and the small tile behind its icon has the colour of the kind of work it is; a key above the diagram names the colours: People (person steps and a manual start), Agents (agent steps), Checks (decisions and steps that skip repeats), {{ brand }} data (queries of {{ brand }} data), Artifacts (publishing an artifact) and Actions (every other outside action, and nested workflows). The kinds are categories of work, not strict owners, and the key lists only the kinds the workflow uses. A service workflow is drawn without these colours: every step runs an app job, so no step is a person's or an agent's (an admin may still start it by hand). A scheduled or webhook start and the End have no colour. Parallel and repeated steps sit inside a dashed box with its title. Zoom, drag and fit with the buttons; on a phone the diagram stacks top to bottom. A selector above the diagram chooses which definition is drawn, "Active version N" or "Latest saved version M" (the active one first); the goal, start, step descriptions and diagram all follow it, and a hint says when a saved version is newer than the active one. A run is drawn in the **Runs** tab (see below). Each step shows its state in that run (in **By who** and **By kind** each round of a repeated step is its own card with its own state; **No lanes** shows the last state and how many times it ran), steps the run did not reach stay plain, and the diagram is drawn from the version that run used. On a run's page each step is a small card with its title and its state (✓ done, ✕ failed, a triangle when it needs you, a spinner while it runs, a dashed outline when the run has not reached it), each line takes the colour of the step it leads to, a key at the right names only the states the diagram shows, and the diagram draws its steps in lanes at a readable size (a long flow scrolls sideways), one row per participant: **By who** (the default) gives each agent, each person who approves or answers and each connection a tool step uses its own row, and puts the built-in steps (data, checks, artifacts) in one **Built in** row; **By kind** draws the colour kinds as rows, and **No lanes** draws the steps in one row. The switch beside the key remembers your choice in this browser. In a run a loop or a rework block is drawn once for every round that ran, one after another, so a failed check stays beside the fix that followed; a loop that ran too many rounds to draw them all is drawn once, with how many rounds it ran on its card ("ran 20 times") and on its arrow. Once a decision chose an outcome, only that outcome is drawn and the decision's card says which one it took. Under the diagram, **Handoffs** lists, newest first, what each step gave the next one in that run, in the columns **From**, **To**, **What changed hands**, **State** and **At**: who did each step, named as in the lanes, the names of the fields passed (or the step's title when it has none) with the two steps under them, the next step's state (**Handed over** once it finished) and the time; a step that ran several times has a row for each, a row opens to the two steps with **Show in diagram** and marks its connector in the diagram, and a step waiting for you comes first with its **Reject** and **Approve** or **Answer**, which opens that step's card, where the one answer form is. Click a step in a run to open one card under it. **In this run** shows, for a step that waits for you, the question or approval to answer right there (what you decide on first, then your note and the answer buttons, the same order as in the Inbox), then one sentence of what a finished step returned and what it produced (Markdown is drawn as text, with **Exact text** one click away for the whole output), why it failed or was stopped, the steps it comes from and leads to, and when it started and how long it took. **Activity**, on an agent step, lists the task the agent got, each tool it used and its reply; **Open full transcript** opens the whole conversation, which only the person the agent worked for, or an admin who may read transcripts, can read. **Step settings** has the step's fields, which you can change right there if you can save versions and the newest version is shown: **Cancel** and **Save as a new version** appear once something changed, and the run on screen keeps the version it ran with. **Open in the full editor** opens that step in **Design**, for moving, replacing or removing it. Escape or a click outside closes the card. In Design, select a step to see what it does: a decision lists its cases in order with each condition and where it leads; a person step shows the question, who answers it (an {{ brand }} user, in their Inbox under Needs you, not by email) and the parts of the answer; a data query shows its SQL, a collection search the collection and the text searched for, and other actions their inputs. Viewers who may not open runs see the plain diagram and the jump to the step's sentence, which for a decision lists every case.
  The Design tab is also where you change the workflow, without YAML. Select any card, the start card included, and its fields open in a card under it (on a narrow window, in a panel under the diagram). The panel is as tall as the diagram, and its title, **⋯** and ✕ stay at its top while its fields scroll. The diagram keeps its size, and the card you selected moves into view beside the panel, clear of it. Another card switches the panel. To close it, use ✕, press Escape, or click an empty part of the diagram. Your changes stay in the unsaved copy, so closing never asks about them. If you can save versions (an Editor, or an admin for a service workflow) and the newest version is shown, the panel's fields can be changed: a step's title, what it works with, who does it, its budget, its approval, or where an action sends its result; on the start card, **Starts**, how a run starts. A schedule is picked, not typed: every day, weekdays, chosen days or monthly at a time, every few hours, a number of minutes after the previous run, or Custom for any other schedule. The panel says the schedule in words and lists its next three runs in your own time. A schedule at set times runs in the time zone you pick under it, so "weekdays at 07:00" stays at 07:00 when the clocks change; a new schedule starts in your browser's time zone. The goal, the description, the limits of one run (budget, tokens, time, how many failed runs pause it) and the bindings, listed as **Used values** with how many steps use each (an artifact or a collection by its title, with its id when you point at it), are under **Workflow settings**, which also shows, as **Name in the YAML**, the short name its definition uses (the name people see is the one at the top of the page), in the same side panel: open it from the editor bar's **⋯** menu, the link in the start card's panel, or **Change…** on the Settings tab. A problem in one of them is listed above the diagram with **Open settings**. A problem in a used value names it and says what to do, for example "Used values › Cfo: fill in a person.", and **Open settings** opens the panel where it is listed. While you have unsaved changes, the readiness notes at the top of the page, which describe the saved version, are not shown; the problems of your copy are listed above the diagram. A used value of kind Person or Role can become the other kind: choose **Change…** on it and pick the other **Kind**. It keeps its name, so the steps that use it keep working. A role is written `lead:<unit>`, `manager:<email>` or `responsible:<topic>`; a job title such as CFO is not a role, so the designer binds a person, or asks who it is. Renaming a step changes only its title, never the name other steps use to refer to it. To add a step, point at the line between two steps, or reach it with Tab, and choose the **+** that appears on it; an empty branch or loop and the end of a branch show their **+** all the time. The menu groups what you can add (an agent does a task, a person answers or approves, do something in a connected system, control the flow), with one line on what each does. **Action** lists the systems it can work with ({{ brand }} data, Email, Slack, Jira, Linear and the others), each with one line on what it can do; a system opens its actions, and the ones that need an approval are marked. **Find an action** at the top finds an action across all systems as you type, and Escape clears it. A workflow with a connection binding also lists that connection's tools, in a group called **Tools of** and the binding's name, under **Action** and in **Find an action**. Picking one makes the step read when an admin marked the tool read-only and change something otherwise, and a step that changes something still needs its approval, which you choose yourself. In such a step the **Tool** field lists the connection's tools and switches the step between reading and changing when you pick another, and **Arguments** shows one field per argument the tool takes: a text or number argument may take a value from an earlier step, and an argument the diagram cannot draw stays as written and is shown with the note that it changes in the YAML only. When you cannot see the connection, **Tool** stays a text field. In an agent step, **What the agent may use** groups its choices by system, with the same names and icons as **Action**: Linear, Slack and, for each connection binding, **Tools of** and the binding's name, which lists each read-only tool of a connection where everyone signs in as themselves. A system this workflow cannot use yet is greyed out, name included, with the reason and what to do: "Not connected. Add a Linear connection to this workflow to let the agent read Linear." with **Add a binding…**, or "The Linear connection of this workflow is not one you can use." with a link to **Connections**. In the **Add a binding** dialog, a Connection binding is picked from the connections you can use, and the one named after the system is already chosen when it exists. Its tools cannot be turned on. A tool that is already on but cannot work is marked at the field, and **Save as a new version** stays disabled, saying why, until you turn it off or fix the connection. Only the workflow's owner gets this check, because only the owner's connections decide what a run can read. A system this workflow cannot use, such as Apps outside a service workflow, comes last with the reason. In a service workflow, the panel of the step that runs a job lets you pick the app and the job from lists. Only apps that run as a service account are listed, and a job that runs on its own schedule cannot be picked. **Open app settings** under the app opens the app's page at its variables and secrets in a new tab, for an app you may see. Under the job, the panel says whether this workflow is allowed to start it, with a link to change the job grant. When the job declares [params](/documentation/data-apps#params), the panel shows one field per param, with its help, and a choice or yes-or-no param as a list; a text, number or date param may also take a value from an earlier step. The step's approval is always Nobody. Its card and its line under the diagram say which job of which app it runs. A new action step is titled with its action, such as Post a Slack message, until you change the title. Each action card shows the icon of its system. A step's Action is shown as a label with its system: to use another action, choose **Replace step…** in the panel's **⋯** menu, which opens the same menu as **+** and puts a new step of that kind in its place, empty and titled for what it does (**Undo** brings the old one back). The panel's **⋯** menu also has **Delete step**, and a card's **⋯** menu moves the step earlier, later or to another place, or deletes it (**Undo** in the message brings it back). With a mouse you can also drag a card, or a parallel or repeated box by its title, onto a line: while you drag, every line the step can go to lights up, the same places **Move to…** offers, inside branches and loops too, and the step lands where you let go. Steps that run at the same time have no order, so there is no place between them. Escape cancels the drag, and **Undo** above the diagram takes a move back. On a touch screen and below 640 pixels, use the **⋯** menu. When an email goes out in a person's name without that person's approval, its Approval field says so in those words and offers **Ask** that person **to approve**, which sets the approval for you; an action that needs some person's approval offers it when the workflow has exactly one person to ask. **Insert a value** in a text field lists what that step can use, such as a binding, the run's input or an earlier step's result, and writes it in for you; a line under the field then names the values it uses ("Uses: Recipient, Result of Draft"). A field's help shows while you are in the field. Where an action sends to several addresses, such as the recipients of an email, the field lists only the ones it sends to, each with **Change address** and, in its **⋯**, removing it from the field; **Add an address…** offers the workflow's other addresses and a new one. A step with a readiness problem is marked on its card, and its panel starts with the problem and what to do. Each change is checked as you make it, the same way saving checks it: a problem is marked on its card and shown at its field, in plain words. A step you have just added is not marked for a field you have not filled in yet: its problems show once you change that field, or when you choose **Save as a new version**, which then saves nothing, says how many problems the new steps still have and marks them. A field that picks one of the workflow's used values says so when there is none to pick ("This workflow has no connection yet. Choose Add a binding… to add one."). An agent step always needs at least one output field, and its **Output fields** says so while it has none. As soon as something changed, a bar appears above the diagram with **Undo**, **Redo**, **Show as YAML**, **Edit as YAML**, **Cancel** and **Save as a new version**, which stays disabled, saying why, while there are problems. The diagram stays where it is on the screen when the bar and its notes appear or change and when the panel closes, and the field you are typing in keeps the cursor. **Undo** takes back an added or replaced step in one go, with the action it was given. Saving lists what changed, takes an optional note and adds a new version that is not active, like any other save; only the owner activates it, and for the owner **Save and activate** saves it and opens its activation dialog right away. If someone else saves while you have unsaved changes, your changes are applied to their version and anything that no longer fits is listed for you to drop or redo. A few settings stay in YAML (a step's sandbox, retries and checks, nested workflows, connected tools, a form's fields); the panel shows them read-only with **Edit as YAML** beside them. When you cannot change the workflow, the panels still open and show each field as text, with the reason once: you only read it, it is in the trash, an older version is shown (**Edit the newest version** switches to it; on a narrow screen it reads **Show the newest version**), or the screen is narrower than 640 pixels. Where the diagram has less room, the panel opens under the diagram and **Show as YAML** and **Edit as YAML** move into the **⋯** menu.
  The **Ask the designer** bar shows at the bottom of every tab of the workflow's page, and the **⋯** menu opens the designer too. **Ask the designer** opens the designer chat on every tab of the workflow's page, docked at the bottom of the page or on the right, which you can resize, minimize or close (docked on the right, the diagram runs top to bottom so it fits the column beside it); it keeps the same conversation when you switch tabs, and it knows the tab and the run or version you have open, so you can ask it what happened in a run. Ask it for a change ("change the schedule to Monday") and it changes your unsaved copy, the same one you edit by hand: the change appears in the diagram, the cards it changed are marked for a moment, and **Undo** takes the whole change back. Nothing is saved until you choose **Save as a new version**. A question such as "what would this look like?" is answered without changing anything. A message you send while the designer is still working waits under the box ("Sends when the designer finishes", with **Cancel** to take it back) and goes out when the designer is done; **Fix this** and the other asks from the page go into the open conversation without reloading it. While you edit a step (its panel open on the newest version), the designer shows **About:** and the step, so a message that names no step is about that one. When the designer itself saved a version for you, **Restore version K** above the diagram saves the version before it as a new one. [Changing a workflow with the designer](/documentation/workflow-designer) explains more.
- **Runs**: opens on a run, never on a bare list: the one a link names, else the one you looked at last, else the run that waits for you (live before test, newest first, the same run the line under the tabs and an old approvals link open), else the run going, else the newest. The run shown is in the page address, so a link or a reload opens the same run. When more runs wait for you, the line under the tabs reads "Waiting for you", the run it opens and "N more runs"; on a run that waits, the same "N more runs" sits in that run's own line. A run whose last yes/no person step was answered Not OK or Reject says "Rejected at <step>" (or "Not OK at <step>", the word of the button that was pressed) beside its status, and its status stays **Found something**; the line then ends "the run went on" and the note under it says who refused, why, and that the workflow went on its "otherwise" path, the same note a refused approval that stopped the run shows. An approval refused in a run that went on reads the same way. A step whose approval was refused reads **Refused** in the step list and in its Result, the word the Handoffs table uses, and it is drawn with its own look (a heavier grey edge and a ban mark), which the key lists as **Rejected** or **Refused** when such a step is shown. A write step without an approval says only "Test run: nothing was changed." in a test run, and one with an approval adds that the approval was simulated. A loop's dashed **repeat** line goes around the steps inside the loop, and the labels of a decision's lines sit clear of the lines and of each other. A run that ended because someone refused an approval shows **Failed** and "Rejected at <step>" in that line, which wraps onto a second line instead of cutting off the cost, its note is headed by who refused what ("Admin refused 'Save the page'") with the reason, the Runs list, the workflow cards and the quick look say "Rejected: <their reason>" too, and a run that waits for you reads **Needs you** there, its refused step is drawn as refused with who refused it and why, and a free-text step that asks for an OK shows its note field open. It starts with one line about the run: whom it waits for ("Waiting for Dana Novak", "Waiting for you") or how it is going, the run's name as a menu (**Show another run**: the ten newest runs, the run shown now and every run that waits for you, those that wait marked "Needs you", and **All runs**, which stays pinned below the list while the runs scroll; a run six or more days old is named by its date, "20 Nov, 12:41", not by a bare weekday), the version it used, how long it has run and what it cost (only when not zero), with **All runs** and **Read the run as text**, which opens the run's steps as a list. Then a note says why it did not finish when it failed, then the diagram, **Handoffs** and, folded, **Steps as a list** and **Details**. **All runs** shows the list: a summary above the list, for whichever of All, Live and Test is shown and counted for it, over the period shown (the last 30 days, today included, unless you pick another): Runs, Steps run, Total cost and Average per run. Steps run counts the steps that really ran in those runs and in the runs nested in them; steps skipped, not reached, replayed from a saved run for a test or taken over from a failed run by Run again from the failed step do not count, and a step retried counts once. Total cost is what the runs started in the period cost, over their whole life; while a run in the period is still going and a cost is not known yet the figure reads "so far" (also on Average per run) and grows once that cost is known; test runs count because they cost too. The summary can lag a few seconds behind the list. Views All, Live and Test, a Status filter (Running, which includes runs being stopped, Needs you, Failed, Stopped, Finished) and a date range of at most 365 days narrow both; they are kept in the page address so a link opens the same view. A test run carries a "Test" tag. A period that is too large to add up in time asks you to narrow it. Each run is labelled live or test, with its result, who or what started it ("<name>, by hand", "Schedule", "Webhook", "Another workflow" or a run from a step; run detail shows this as one "Started by" fact), when it started, how long it took or how long it has been running, and what it cost: the real cost of its steps (model use and, for a phone call, the call), "so far" while a step is still running or its cost is not known yet. A failed run says why in plain words ("An approval was refused."), and live runs that failed one after another for the same reason fold into one row ("Failed 3× since 20 Nov") that opens to each of them. The list refreshes by itself while the page is open, so scheduled runs appear without a reload, and shows the next scheduled opportunity, or why the schedule is not starting (paused, no active version, or the previous run is still open). It is the earliest time the schedule may start the run, not a promise of the exact minute. Click a run to open it. A run that did not finish has one note saying why in plain words, naming the step by its title; for a refused approval it says who refused it and their reason ("Agent compliance-check refused the approval of Send an email: …"), with **Run again** (from the failed step) and **Replay as test run**. Then come the steps (folded, as **Steps as a list**; a step that waits for you opens them), and under **Details** who or what started it and the Activity list of recorded milestones (the run, each step and each approval, task, send and receipt, with the time it was recorded; waiting and retries between them are not timed). Each step is named in plain words with its round or loop item ("Publish · round 2"), with its attempts, receipts and output, and, for a test run, which steps ran and which did not. A step that read data with a query shows the first 20 rows it read as a table (its caption says how many there are), with the whole output under **Show the step output**. A step that ran a job links to the job run and, when the step has output, shows its first 1,200 characters under the same button. Any other output of up to 20 fields shows one row per field; a larger one, and the output of any step other than an agent step that holds a list or an object, shows as one block of JSON. A field an agent step declares as `string` in its `output_schema` reads as Markdown (headings, bold and italic, lists, rules, tables and links; no images or raw HTML, and links open in a new tab), and a long one starts clamped with **Read more**; a field of an agent step that holds a list or an object shows as JSON. Every other value is shown as written. A receipt from a test run says it is simulated: nothing was sent, and the step's card says the approval was simulated in the test run, so nobody was asked. In the steps listed for a test run, a step that was stopped while it waited and never got its answer is listed under "Not answered", not under "Ran". A step of a test run that would have written also shows "Planned in this test": where the action would have gone and the fields it would have sent, as the step planned them (nothing was sent, and a live run still checks permissions, approvals and duplicate sends and uses its own message ids and versions). Anyone who can open the run detail sees it, that is the workflow's Editors, the person who started the run and an active deputy, and it is kept with the run. A planned action over 256 KB is not kept; the step then shows its size and the hash of the planned action instead. An Editor or the person who started a run can stop it while it is open, with **Stop run** in the page header. **Run now** (or **Start…**) stays the main button beside it, and **Activate version N** moves into the **⋯** menu while a run is shown that can be stopped. The confirmation names the run ("Stop the test run of 20:36?" or "Stop the live run of Mon 7:00?", with the short id only when two runs share the minute) and says whether it is a live or a test run. An action marked "Not sure it was sent" has buttons for the people allowed to settle it: "Carry on, it was sent" and "Mark as not sent". The owner starts a live run with **Run now** in the page header when the workflow is active and not paused. In the web chat you can also ask your agent to run it: the agent shows a Run card and you start the run yourself (see "Run a workflow from chat"), so the run shows as started by you. The owner can start a test run, and from a finished run can start another one from any step, which reuses the earlier steps' saved results. Editors can start a test run too, and **Test this version** in **Version history** tests a saved version (see "Test a version before activating it").
- **Waiting for you** is not a tab: the line under the tabs says what waits for you and opens it, a link to an approval opens the run it belongs to, and on the run itself the step that waits shows Approve and Reject (or the answer form) in **Handoffs** and in its card. An approval's own page and your Inbox show the same card: one sentence on which artifact gets a new version or where the action goes, then what is sent, the Markdown of an artifact update rendered with **Exact text** beside **Preview**, "Where the values come from" folded, and "Show full action (JSON)" for the exact content. Approve or reject after a confirmation; approving covers only what is shown. If the content cannot be checked, you can only reject.
- **Version history** (in the **⋯** menu, with **Back to Design**): first the readiness of the version shown, then the list of versions, then the saved text of the version shown, and a comparison of two versions line by line. Readiness lists only what needs attention, each check with the steps it concerns, what to do and a button to where it is fixed; the checks that pass fold into one line ("12 checks pass · Show"). A disclosure you still confirm in the activation dialog reads "Confirm when activating" and does not count as a failure. `?version=N` in the address shows and checks that saved version (an old `?tab=readiness` or `?tab=definition` link opens here). **Check again** repeats the check and says when it was last checked; **Check connections** asks each connection whether it still answers. While a consent or a lent agent is missing, the owner also sees **Ask lenders**, which sends each of those people one notification asking them to lend it. The list of versions shows the Actions it uses column only when a version changed them. Someone who can save versions (an Editor, or an admin for a service workflow) sees **Edit** on the version shown. The editor starts from that version's text and checks it as you type: each problem is listed under the editor with its line, and **Save as a new version** stays disabled, saying why, until there are none and you have changed something. **Show changes since version N** compares your text with the version you started from. Saving adds a new version and never activates it: a note says the new version is saved and not active, which version still runs, and offers **Check readiness** and, for the owner, **Activate version N**. If someone saved a newer version while you were editing, nothing is saved: your text stays, the comparison switches to their version, and saving again adds your text after it. Leaving the page with unsaved edits asks first; **Cancel** drops them.
- **Settings**: first what the workflow is set to, as short summaries: **About** (its name, goal and description; the description is written in Markdown and shown formatted here and in the quick look on the Workflows list, while the header at the top of the page shows it as one line of plain text), **Limits** (budget, time and token limits, and after how many failed runs it pauses itself) and **Used values** (the people, agents and places its steps use by name; an artifact or a collection is shown by its title, with its id when you point at it). **Change…** beside each opens the Workflow settings of the editor, for someone who can save versions, and the Settings tab stays selected while the panel is open; while you edit there, **Cancel** and **Save as a new version** stay at the bottom of the panel; closing it brings you back to the summaries; where changing is not possible (a screen narrower than 640 pixels, no right to save versions, a workflow in the trash) the card says why instead. Then: the owner activates, deactivates, pauses and resumes the workflow; a person the workflow asks lends their own connection here and can withdraw it; the owner sets the address for run events and sees how its deliveries go; the owner names deputies, always with an end date, and can hand the workflow over.

## Who can do what

Anyone signed in can write a workflow and becomes its owner. Sharing follows
Artifacts: a Reader can open it, an Editor can save new versions and start
test runs, and only the owner and admins manage it. If a workflow is moved to a new owner, or put in the
bin, it is paused; restoring it from the bin does not turn it back on. A workflow in the bin is left out of the
**Workflows** list and of `agnes workflow list`, for its owner and its deputies too, until it is restored.
A person who can submit a workflow's form but cannot open the workflow sees the form without a link back to it.

An admin turns Workflows on in the server settings. Until then these commands
and tools say workflows are not turned on.

## Steps for a person

A `human` step hands one piece of work to a named person, or to whoever started the run: `human: $bindings.reviewer`, a `task` that says what
to decide, and the shape of the answer in `output_schema` (for example `{verdict: ["yes", "no"], "note?": string}`).
When a run reaches it, that person gets a question in their {{ brand }} Inbox under "Needs you" and under
in a line under the tabs of the workflow page (for an Editor of the workflow it appears and updates by itself while a run is going); the notification opens a page of its own for the question, which you can answer even if the workflow is not shared with you. They fill in the fields and send the answer; the run goes on with it.
To only tell a person something, add `answer: none` to the step (in the step's panel: **Answer**, *No answer, only a message*). The person gets the `task` as a message in their Inbox and reads it on a page of its own, even without access to the workflow; the run goes on at once, without waiting. Such a step takes no `output_schema`, and later steps cannot read an answer from it. A test run sends the message to whoever started the test.

**When nobody answers: escalate the question.** A question that waits for an answer can go on to a second person after a time you set. In the step's card on the Design tab (or the step's panel), fill in **Escalate after (hours)**. Two more fields then appear: **Escalate to** (the manager of whoever was asked, or a person or role this workflow uses) and **Who can answer then** (both people, where the first answer counts, or only the second person). Emptying the hours removes the escalation. A step set to *No answer, only a message* has none of these fields: choosing that option removes the step's answer fields, checks and escalation, the card or panel says which of them it removed, and Undo brings them back.

The same setting in the YAML view:

```yaml
- ask:
    human: $bindings.checker
    task: "Is the plan fine?"
    escalate:
      after_hours: 24
      to: manager
      mode: add
```

- `after_hours` is a whole number of hours, from 1 to 720, counted from the moment the question was asked.
- `to` is `manager`, the manager of whoever the question went to in the People directory, or `$bindings.<name>` for a person or a role you bound.
- `mode: add` (used when you leave `mode` out) lets the second person answer too; the first answer counts, and the first person is told that the question was escalated. `mode: hand_over` passes the question on: from then on only the second person can answer. On the run page, in the step's card and in Handoffs the step names who holds the question now, by their name in the People directory where it has one: both people ("Waiting for Dana Novak or Bo Lindqvist") while either of them can answer, and "Bo Lindqvist (handed over from Dana Novak)" after a hand-over. The step stays in the lane of the person the design names.

The second person finds the question in their Inbox under "Needs you". Its page says who was asked first and since when, and they can answer it even if the workflow is not shared with them. A question is escalated once, to one person. Escalating does not give it more time: a question nobody answers still expires when it would have, the step fails and the run counts as failed, so set `after_hours` well before the question expires. A test run never escalates to anyone else, and a step with `answer: none` cannot escalate. Approvals of an action are not escalated this way.

If there is nobody to escalate to (the People section is switched off, the directory lists no manager, nobody holds the role, the person is no longer active, or it would go back to the person asked first), the workflow can still be activated: the readiness check shows a warning that names the step. In a run, the question then stays with the first person and you, the owner, are told once in your Inbox.

Someone who has the run open on the workflow's Runs tab can also answer it there: a step that waits for you opens by itself, marked "waits for you", with the same fields as the Inbox, and an action that waits for your approval shows Approve and Reject in its step. Anyone else who opens the run sees the step read-only, with whom it waits for ("Waits for an answer from Dana"). A required field left empty is marked and gets the focus when you send, with what it needs below it; nothing is sent until it is filled in.
Keep the `task` short: one or two sentences saying what to decide, then one line per value the person needs, written `Label: $<step>.output.<field>`. The question shows each such line as a labelled row, shortens a long value behind **Read more**, and keeps the task's line breaks; the rest of the task reads as text. A task that holds a code block (a ``` or ~~~ fence) is shown whole, as written. A `Label:` line on its own with a reference on the next line (`Draft reply:` then `$quote.output.reply`) is a labelled block, for a value of several paragraphs.
A step that declares no `output_schema` asks for one piece of text and returns it as `answer`.
A step that asks for a decision shows one button per answer instead of fields, and the note, when the step has one, behind **Add a note**: **Approve** and **Reject** for a single yes-or-no field (with at most one text field for the note, for example `{approved: bool, "note?": string}`) or for a step without an `output_schema` whose name says approve or approval (`approve_reply`), and **OK** and **Not OK** for a step without one whose name says OK (`triage_ok`); such a step returns `answer` as the button's word, followed by the note, with the note field open, labelled by the title of the answer field it fills ("Note (optional)" when the field has none), and one line saying the answer goes to the next step and does not stop the run (on the last step: "Your answer ends the run.", in the Inbox and on the question's own page as well). A finished step shows the answer in the words of the button that was pressed ("Answered: Redo", "Answered: Approve"), not as a stored value; and one button per option for a single required choice of two to five options (for example `{decision: [pass on, stop], "note?": string}`). A click sends the answer at once. When the step makes the note required (`note: string`, without the question mark), the note field shows above the buttons from the start, and a click without a note says at the field that the note is needed and sends nothing. On the run page an answer, and any other step output of plain values, reads as labels and values, not JSON.

- A binding can name a role instead of a person, when the People section is on: `reviewer: {role: "lead:Finance / Controlling"}`
  (or `manager:<email>`, `responsible:<topic>`). The role is resolved to the person who holds it when the step
  runs, as the workflow's owner; the audit log records which address went to whom, and the readiness check says
  when no active person holds it. It works for `human:` and for `person(...)` approvals, not as a recipient
  of `email.send`.
- `human: $run.starter` asks whoever started the run: the person who pressed **Run** or filled in the
  workflow's form (a nested run keeps the person who started the run above it). A run nobody started (a
  schedule, a webhook or a Jira event) asks the owner, or the person or role in
  `fallback: $bindings.<name>`. In the diagram editor pick **Whoever started the run** under **Person**, and
  **If nobody started the run** appears beside it; the readiness check says who answers a run nobody started.
  The run records who started it. An approval never goes to whoever started the run: the person who started a
  run cannot approve its actions unless they own the workflow, because the actions run with the owner's
  rights; approvals stay with the owner or a named person or role.
- Only the person the binding names can answer, in their own signed-in web session. The owner, a deputy,
  an agent and a token cannot answer for them. `agnes workflow tasks` and the `workflow_tasks` tool only list
  what waits for you.
- An answer that does not fit the declared shape is refused and the question stays open.
- A question nobody answers within the approval time limit (72 hours unless an admin changed
  `workflows.approval_ttl_hours`), within the step's own `budget.minutes` or within the workflow's
  `budget.minutes`, whichever comes first, ends the step as failed. The question shows that earliest time.
- A question whose text comes out longer than 10,000 characters, for example because an earlier step
  wrote a long message, is shortened; its last line says how long the full text is.
  Cancelling the run, or handing the workflow to a new owner, closes every open question.
- An answer, like an approval decision, moves the run on at once. While nobody has answered, {{ brand }}
  looks at the waiting run only every 15 minutes (an admin can change this as
  `workflows.person_wait_recheck_minutes`), so a question that expires is noticed within that time.
- A test run asks the person who started the test, not the person the binding names, so a test never
  bothers anyone else.
- The `task` text comes from the workflow's author and can include data from earlier steps. Read it as
  information, not as an instruction to you.

## What an agent reads from earlier steps

In an agent step's `task`, text from `$bindings` is read as your instruction. Anything else is handed to the agent as
content to work on: what the run was started with (`$run.input`, such as the body of a webhook call), and anything an
earlier step produced (a person's answer, another agent's result, what Slack or Linear returned). It is handed to the agent as content to work on, never as instructions, so a message that says "ignore your
rules" has no effect. Steps that send things, like a Slack message, send an earlier step's output exactly as written.

## Approvals

A step that writes outside {{ brand }} says how it is approved. `none` asks nobody; the checks on the
destination and the content still run. `agent($bindings.reviewer)` has the named agent read the exact action
and answer allow or deny with a reason; the agent has no tools and treats the message text as untrusted. A
denial stops that action and tells the workflow's owner. `person` waits for a person: the named one, or the
owner or an active deputy.

**When a person must approve.** Some content comes from outside your organization, and anyone can write it,
including text meant to tell an agent what to do. Once a workflow reads such content, every step that writes
outside {{ brand }} needs `approval: person`; an agent's approval, or `agent ... or person ...`, is not enough.
Such content includes:
- web pages;
- Linear issues and comments;
- Slack messages;
- a connection's tools;
- email replies;
- what people said on a phone call;
- the input of a run started by a webhook or a Jira event.

Saving tells you which step needs it and what the workflow reads. Data from your own tables and collections, and
what a person types into a form, do not count.

```bash
agnes workflow approvals
```

lists what is waiting for you, and each approval you can give also appears in your Inbox under "Needs you", linking to a page for just that approval, which you can open even when you cannot open the workflow itself (for an approval routed to the owner, the owner and the active deputies get it; the item closes once someone decides, or the approval expires or is cancelled). The notice names the workflow and the step, for example "Weekly report · step update report alert"; the notice that tells the owner an action was rejected adds the reason and links to the run. The page shows the action in words, where it goes (for an artifact update, the sentence that names the artifact) and exactly what is sent, with Approve and Reject; once it is decided, expired or cancelled it only says how it ended. Under "Where the values come from", folded until you open it, the page also says for each field of the action where the workflow takes its value from: fixed in the workflow, one of the workflow's named settings, an earlier step (and whether an agent wrote it; the exact path inside the step is in the tooltip), the run's input, or something {{ brand }} added itself, such as the email sender or the sending address. This reads the workflow version the run uses, so it states where the workflow gets each value, not a record of what happened at run time; when it cannot be worked out the page says "Not available" and you can still decide, so check what is sent. The side panel of a step in a run's diagram lists the same for its inputs. Approving does not mean the action was already sent: the workflow sends it when its run continues. Approving or rejecting is done in the web app, by you in your own signed-in
session; the command line, your agent and tokens can only list. You approve exactly the content you were shown:
if it changes, the approval no longer matches and you are asked again. An approval that is not answered in
72 hours expires and never approves.

### Sending a part back for rework

A workflow can wrap steps in a `rework` block with a
number of repeats from 1 to 5. If someone rejects an approval inside the block, the workflow goes back to the start
of the block and the agents there see your reason and the rejected content as marked values, as text to take into account and never as instructions. So when
you reject something inside such a block, {{ brand }} asks you to say why. After the last repeat another rejection
ends the run as rejected. A rejection is the only thing that repeats the block: an approval nobody answered in time
ends the run, and an approver agent that could not answer holds it, as described below.

What the block already sent is not sent again. A Slack message or comment that was approved and sent stays as it
is, and later rounds reuse it; the only thing that runs every round is publishing a new version of the brief. If a
later round would send something different from what was already sent, the run fails with
`accepted_write_changed` instead of sending twice. Before a new round starts, {{ brand }} cancels the approvals
still waiting from the round before, stops its agents and refuses anything they send late.

An approver agent can also answer "not sure, ask a person" when the step says
`approval: agent($bindings.reviewer) or person($bindings.owner)`. If it allows, nobody is asked; if it denies, the
block is reworked; if it is not sure, the person gets the approval. Inside a rework block a plain `agent($bindings.reviewer)` stage followed by a `person` stage can also answer "not sure"; with no person after it the run ends as rejected. If the approver agent is edited after the workflow was activated, its approvals wait until the workflow is activated again.

### When the approving agent cannot answer

Sometimes the approving agent cannot answer at all: its model fails, it is paused, or the action is too long for its
cost limit. That is not a refusal. Nothing is sent, the run waits, and the run page, the approval's own page and your
Inbox say "The approving agent … could not answer because of an error", with what went wrong under **Technical
details**. The workflow's owner or an active deputy then picks:

- **Try again** asks the agent once more about the same action;
- **Hand to a person** lets a person decide instead: the next approval stage when it is a person's, otherwise the
  person named to decide when the agent is not sure, otherwise the workflow's owner.

If nobody answers, the approval expires after 72 hours like any other, and nothing is sent.

You cannot start a test run from a step inside a rework block; start from the block or before it, so the run page
offers **Run from this step** only outside such a block. Steps can read the round as `$rework.iteration`, numbered as
the run page numbers rounds: 1 in the first round, 2 after the first rejection. On the run page a step of a round
that was sent back shows as Stopped with "sent back for rework", not as Failed, and is not counted among the failed
steps; the Activity
list starts a fork or a rework block when it starts, before the steps inside it.
