# Metrics and business definitions

**In Agnes:** Definitions

Your organization records once what "revenue", "churn" or "active customer" means, and agents are instructed to use that agreement.

> **Status:** Available

## Why it matters {#why}

Ask three people to calculate monthly recurring revenue and you can get
three different numbers: one leaves out trials, one counts refunds, one uses
a different date. An AI assistant that sees only table and column names
writes a plausible calculation on the spot, and it is hard to tell from the
agreed one.

Agnes keeps **agreed definitions**: the metrics and business terms your
organization has settled on, with the calculation, the caveats and the
words people use for them. When a definition exists, every agent is
instructed to look it up and use it before it writes a query, and Agnes
warns when a query appears to break a recorded rule. These are guides and
warnings, not a lock: they make a different number less likely and easier
to spot, but never stop a query.

**A concrete scenario.** The finance team records net revenue as "excluding
cancelled and returned orders". A product manager asks the chat for net
revenue by region for Q2. The agent reads the definition, applies the
exclusion, and lists the metric under **Sources**. A sales analyst who asks
from Claude Code on her laptop is pointed to the same definition. When
someone thinks a number looks wrong, they ask the agent to flag it, and the
report lands in a queue an administrator works through.

## What you can do {#can-do}

**Look up any agreed definition** · Available — **Definitions** lists
semantic models (structured descriptions of your data), all metrics and all
glossary terms you can see, with search across all three.

**Read a metric in full** · Available — A metric shows what it measures,
the tables it uses, the dimensions you can break it down by, other names
people use for it, its calculation and notes with caveats.

**Use the same words as everyone else** · Available — A glossary term gives
a short, agreed meaning for a business word. When your question uses such a
word, the agent is instructed to look it up first.

**Get answers that follow the definitions** · Available — The agent checks
for definitions on its own and should tell you when it departs from one
because you asked for something custom.

**Get warned when a query breaks a recorded rule** · Available — When a
definition records a rule (for example "net revenue must exclude cancelled
orders") and a query appears to miss it, the result arrives with a warning.
The check is a best-effort text match and never blocks the query.
**Requires:** a semantic model that records such rules.

**See what an answer relied on** · Admin turns on — In the web chat, an
answer with figures shows a **Sources** row with the tables, metrics,
glossary terms and documents the answer *declared*. A source nothing in the
answer actually ran on is marked unverified, and **none declared** means
the answer named no source for its figures. It is a check aid, not a
complete record of everything the agent did.
**Requires:** web chat, which an admin turns on.

**Report a number that looks wrong** · Available — Ask the agent to flag
it, or file it from the command line. The report carries your question, the
SQL and the metric used. The agent may offer to flag an answer it could not
fully back up, and it asks first.
**Requires:** Postgres app-state.

**Propose a new definition** · Available — If you agree on a definition in
a conversation, the agent can offer to submit it. An administrator's
submission takes effect immediately; anyone else's goes to an administrator
for review.

**Bring definitions from where they already live** · Available — An admin
connects Keboola (metrics and glossary), Databricks (Unity Catalog metric
views), Snowflake (semantic views), a git repository or a direct upload, and
Agnes keeps them in sync on a schedule.

**Know whether the layer is complete** · Available — Administrators see
which data sources have definitions and which syncs failed.

## How it looks {#looks}

```screenshot
path: /semantic-layer?tab=all_metrics
state: All metrics tab with 10+ metrics from at least two categories (the starter pack is enough), one metric expanded showing description, SQL and Notes
crop: tab bar and list area, without the rail
caption: Every agreed metric in one list, with its calculation and caveats one click away.
```

```screenshot
path: /chat
state: a finished answer to "What was MRR last quarter?" with the Sources row expanded showing a metric and a table, and an Assumptions row
crop: the answer card only
caption: Under every answer, a Sources row shows what the answer declared, or "none declared", and the assumptions it made, so you know how far to trust a number before you share it.
```

```screenshot
path: /admin/semantic-layer
state: Health tab with at least one source listed and its last sync status
crop: main panel without the admin sidebar
caption: Administrators see which sources synced, which imported nothing, and which reports are waiting.
```

**Walkthrough.** In **Definitions** → **All metrics**, search for
"retention" and read the **Notes**. Then ask by name: "What was net revenue
retention in Q2 2026, using our registered definition?" Open **Sources** to
confirm the metric was used. If the number still looks off, write "Please
flag this as a semantic-layer issue".

## Who controls it {#controls}

- **Everyone signed in** can read the definitions they have access to, ask
  with them, flag a wrong answer and propose a definition.
- **What you see follows your data access.** A semantic model is visible
  when one of your groups was granted a data package the model is linked
  to, or the model itself. See [Company data and access](p02-trusted-data).
- **Administrators** connect definition sources, approve proposals, link
  models to data packages, and work the coverage, health and feedback
  queues. A muted health finding always records who, when and why.
- **Imported definitions are edited at their source.** A model from
  Keboola, Databricks, Snowflake or git cannot be edited inside Agnes,
  because the next sync would undo the change; Agnes says where to change
  it.
- **No switch.** Definitions are on for every instance. The **Sources** row
  needs web chat; the feedback queue, coverage tags and mutes need Postgres
  app-state.

---

*Below: for builders*

## How it works {#how}

```diagram
title: Where definitions come from
kind: layers
nodes: Keboola metrics and glossary; Databricks metric views; Snowflake semantic views; Git repository or upload; Adapters; Ossie document (stored whole); Metrics, glossary and column notes (projections)
edges: Keboola metrics and glossary -> Adapters: connection; Databricks metric views -> Adapters: connection; Snowflake semantic views -> Adapters: connection; Git repository or upload -> Adapters: git / upload; Adapters -> Ossie document (stored whole): validate + store; Ossie document (stored whole) -> Metrics, glossary and column notes (projections): project
caption: Every source becomes one stored document; agents read projections of it.
```

```diagram
title: How an agent uses them
kind: layers
nodes: Ossie document (stored whole); Agent instructions; Metrics, glossary and column notes (projections); Agent; POST /api/query; Semantic validator (advisory); Answer with Sources
edges: Ossie document (stored whole) -> Agent instructions: one line per model; Agent instructions -> Agent: look up before computing; Metrics, glossary and column notes (projections) -> Agent: metrics_list, metric_get, glossary_search; Agent -> POST /api/query: SQL; POST /api/query -> Semantic validator (advisory): after execution; Semantic validator (advisory) -> Agent: semantic_validation warnings; Agent -> Answer with Sources: declared metrics and tables
caption: The query path attaches advisory warnings to the 200 response after the statement has run; it never blocks the query.
```

A **semantic model** (datasets, columns, relationships, metrics and
instructions for AI) is stored whole as an
[Apache Ossie](https://ossie.apache.org/) document, validated against a
pinned schema. The metric list, glossary and column descriptions are
**projections** of that document and can be regenerated from it. A metric
record carries its type, unit and **grain** (the level it is calculated at,
such as per customer per month), its tables and dimensions, synonyms, SQL,
ready-made variants and notes.

Sources arrive over three transports (git, upload, an existing data-source
connection), each through an **adapter** whose contract is "return Ossie
documents as text". Every projected row carries its source, and a sync
removes only rows from its own source, so two sources never delete each
other's definitions. A sync that cannot reach its source fails loudly and
imports nothing. All sources refresh on one schedule (every six hours by
default).

Every agent session gets a one-line summary of each model it can read, plus
the standing rule: before computing a business metric, read its registered
definition and adapt that SQL. This applies to the web chat, named agents,
Slack, the agent API and the analyst's Claude Code workspace. It is an
instruction, so an agent can still deviate.

A business rule can be written as a **constraint** in the document. The
validator checks it by best-effort text matching, not SQL parsing; today
the statically checkable kind is `required_filter`. On `POST /api/query` the
check runs **after** the statement has executed: when an error-severity
constraint appears violated, or a used metric has no expression for the
engine that ran the query (for example a Databricks-only metric), the `200`
response carries a `semantic_validation` object with `warnings`. It never
blocks, never changes the status code and never alters a row. To check a
statement before running it, call the validator directly.

### Example: check a query against the definitions

**Prerequisites:** the Agnes CLI signed in (or a Personal Access Token for
REST), and at least one valid semantic model you can read.

```bash
agnes semantic-model validate-query \
    "SELECT region, SUM(amount) FROM orders GROUP BY 1"
```

The same call over REST:

```bash
curl -X POST https://<your-agnes>/api/semantic-models/validate-query \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{"sql": "SELECT region, SUM(amount) FROM orders GROUP BY 1"}'
```

**Expected result:** the CLI prints `VALID` or `INVALID` with a summary, a
note that detection is a best-effort text match, and any violations as
`[severity] name: reason`. The JSON carries `available: true`, `valid`,
`used_datasets`, `used_metrics`, `violations`, `post_execution_checks`
(rules that can only be judged on the result), `locally_executable` and
`summary`.

**Typical error:** no model is readable for you. The response is
`{"available": false, "error": "no_semantic_model", ...}` and the CLI
prints "No semantic model is available to validate against." Ask an admin
to import a model or link one to a data package you were granted.

## Build on it {#build}

CLI (any signed-in user):

```bash
agnes catalog --metrics                      # registered metrics and categories
agnes catalog --metrics --show revenue/mrr   # one metric's SQL, rules and notes
agnes glossary search "active customer"      # what a business term means here
agnes search "retention"                     # metrics, glossary, tables and documents together

agnes semantic-model search revenue          # models you can read
agnes semantic-model export <slug> -o model.yaml
agnes semantic-model validate model.yaml     # offline document check, no server needed
agnes semantic-model apply model.yaml        # admin: live; others: queued for review
agnes semantic-model feedback submit "What was churn in March?" \
    --metric revenue/churn_rate --comment "Counts paused accounts as churned"
```

REST (Personal Access Token as `Authorization: Bearer`):

```bash
curl https://<your-agnes>/api/metrics -H "Authorization: Bearer $PAT"
curl "https://<your-agnes>/api/glossary/search?q=active%20customer" -H "Authorization: Bearer $PAT"
curl https://<your-agnes>/api/semantic-models/<slug>.yaml -H "Authorization: Bearer $PAT"
```

Also: `POST /api/semantic-feedback`.

MCP tools: `metrics_list`, `metric_get`, `glossary_search`,
`get_semantic_context`, `semantic_model_search`, `semantic_model_get`,
`validate_semantic_query`, `apply_semantic_model`, `flag_semantic_issue`.

Admin CLI:

```bash
agnes admin metrics import docs/metrics/ --dry-run   # starter pack of example metrics
agnes admin semantic source add --kind git --name "Finance models" \
    --repo-url https://example.com/semantics.git --ref main --glob 'semantic/**/*.yaml'
agnes admin semantic source sync <source-id>
agnes admin semantic coverage
agnes admin semantic health
agnes admin semantic feedback list --status open
```

## Extend it {#extend}

- **A new semantic source format**: write an adapter with one method,
  `extract(config) -> list[str]`, returning Ossie documents, and register it
  in `src/semantic/adapters/__init__.py`. Validation, storage and pruning
  are shared.
- **Definitions as code**: keep Ossie documents in a git repository and
  register it as a source; review changes as pull requests in your own repo.
- **Rules agents are warned about**: add `required_filter` constraints to a
  document so a query that forgets them comes back with a warning.
- **Authoring with an agent**: the `semantic-layer-building` skill guides an
  agent through modelling datasets, metrics, relationships and glossary for a
  source that has no semantic layer upstream (for example Jira).

## What's next {#next}

Not available yet; designed only:

- **Corrections from findings.** A design proposes that facts agents
  discover about specific tables and columns (a misleading column name, a
  placeholder value) become verified edit proposals: Agnes checks the claim
  against the data before anyone reviews it, and applies an approved
  correction as an annotation that survives syncs from the source.

## Learn more {#more}

- User guide: [Metrics, definitions and the glossary](/documentation/metrics-and-definitions)
- User guide: [Finding and adding data](/documentation/finding-data)
- Related pages: [Company data and access](p02-trusted-data),
  [Chat with Agnes](p01-ask-agnes),
  [Company knowledge](p04-company-knowledge),
  [Agents that work for you](p05-agents),
  [Connect your own tools](p09-your-tools),
  [Technical deep dive](t-technical-deep-dive)

<!-- sources: app/user_docs/metrics-and-definitions.md, docs/semantic-layer.md, .claude/rules/semantic-layer.md, src/semantic/adapters/__init__.py, config/claude_md_template.txt (Metrics Workflow), app/api/semantic_models.py (~1490-1620: semantic_validation_for_query "never blocks", validate-query endpoint, no_semantic_model), app/api/query.py (~2502 advisory attached after execution; QueryResponse.semantic_validation ~776), src/semantic_validation.py (required_filter, best-effort text match, result keys), cli/commands/semantic_model.py (validate-query output), app/web/static/js/chat.js (~3146-3290 Sources row: none declared, unverified), app/switches.py (chat default off; no semantic-layer switch), services/scheduler/__main__.py (SCHEDULER_SEMANTIC_SOURCES_REFRESH_INTERVAL 6h), app/api/semantic_feedback.py, app/api/metrics.py, app/api/glossary.py, app/api/mcp/foundation_tools.py, cli/commands/{glossary,catalog,admin_metrics,admin_semantic}.py, docs/metrics/, docs/superpowers/specs/2026-10-08-semantic-layer-edits-from-findings-design.md, REVISION-1.md §4 -->
