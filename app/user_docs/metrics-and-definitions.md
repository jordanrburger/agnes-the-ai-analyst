---
title: Metrics, definitions and the glossary
summary: Find your organization's agreed definitions of metrics and business terms, make sure answers use them, and report an answer that looks wrong.
section: Working with data
order: 20
---

Ask three people to calculate "monthly recurring revenue" and you can get three different numbers. One excludes trials, one counts refunds, one uses a different date. {{ brand }} avoids this by keeping **canonical definitions**: the metrics and business terms your organization has agreed on. When a registered definition exists, the agent is instructed to use it rather than invent its own calculation.

## Where to find definitions

Open [Semantic layer](/semantic-layer) for semantic models, the glossary and, by default, the list of every metric you can read (the **All metrics** tab). When an admin has turned on metric governance, the **All metrics** tab opens the [metric catalog](/metric-catalog), a list of every metric you can read, whichever model it came from, with owners and approvals, and the [certified queries](/certified-queries) list is one click away: a **Certified queries** link under the tabs of the Definitions page, and a **Certified queries** tab on the metric catalog and certified query pages. These pages are part of Definitions, not separate entries in the left navigation: open Library and choose **Definitions** beside the tabs, then move between them from the strip at the top of each page. The Definitions page has these tabs:

| Tab | What it lists |
|---|---|
| **Semantic models** | Structured descriptions of your data: which tables exist, how they relate, and which metrics are defined on them. Open a model to browse its contents. |
| **All glossary** | Business terms and what they mean here, such as "active customer" or "churned account". |

To go straight to a list, open [All metrics](/semantic-layer?tab=all_metrics) or [All glossary](/semantic-layer?tab=all_glossary). With metric governance on, the **All metrics** address opens the [metric catalog](/metric-catalog) instead. When a search on the Definitions page finds nothing on the tab you are on, it tells you which of the other tabs has matches.

### Reading a metric

The metric catalog and certified queries show **Deleted user** for a saved
user reference whose account has been removed.

Click a metric in the metric list to open it. Depending on how it was defined, you'll see:

- a description of what it measures
- its type, unit and **grain** (the level it's calculated at, such as per customer per month)
- the tables it uses and the **dimensions** you can break it down by
- **synonyms**, other names people use for it
- the SQL that calculates it and, sometimes, **Variants** (ready-made breakdowns)
- **Notes** with caveats, such as "excludes internal test accounts"

If a metric belongs to a semantic model, **Open in the model** takes you to the full context.

### Approved metrics

A metric can be **approved**: its owner (or an admin) has signed off on the exact calculation behind it: which table it reads, the aggregate, the filters that always apply and the breakdowns and time grains allowed. The approval is shown with the metric (`agnes catalog --metrics --show <id>` prints an **Approval** line) as one of three states:

- **approved**: the definition today is the one that was signed off.
- **lapsed**: it was approved once, but the definition has changed since. Treat numbers from it as unverified until the owner approves it again.
- **none**: nobody has approved it yet. The definition is still the registered one, just not verified.

An approval also records a maximum age for a number, and whether an admin approved it in place of the owner.

#### Approving a metric

Approvals are available only when an admin has turned on metric governance on this instance; otherwise metrics have no owner or approval state and the **All metrics** tab on the Definitions page is the list. With it on, open the **All metrics** tab of the Semantic layer ([metric catalog](/metric-catalog)) to browse every metric you can read. Search by name, synonym, id (a part of it is enough) or domain, and narrow the list by **Domain**, **Source**, **Model**, **Owner** (All, Mine, Unassigned) and **Approval** (All, Needs attention, Approved, Lapsed, Not approved). **Needs attention** lists the metrics you own that are not approved or have lapsed; admins also see metrics with no owner and every lapsed one. While it is active the page says what the view means, and each row shows why it is there: **No owner**, **Approval lapsed** or **Your approval needed**. The filters are kept in the address, so a shared link opens the same view. An admin assigns the owner by searching for a person by name or email. Admins reach the request queue from the **Certification requests** link beside the search box.

Click a metric to open it. The **Definition** section shows what the metric is and which model declares it; the **Approval** section shows who approved it and when. Only the owner or an admin can approve it; everyone else sees the saved approval read-only. For the owner or an admin the section shows the contract the approval would certify next to the canonical SQL:

- the registered table and the aggregate, which you cannot change
- the time column (the date column that says when each row happened), the grains (day, week, month) and the breakdown dimensions; when the metric declares a daily, weekly or monthly grain, that grain is preselected
- **Convert text to date**, for a time column that is stored as text
- the required predicates, which are combined with AND and apply to every number
- the maximum age of a number: 1 hour, 6 hours, 24 hours (the default) or 7 days

The time column must be a date or timestamp column; a text column is refused as not temporal. If the table's time column is text, choose **Convert text to date** (or **Convert text to timestamp**, or `--time-column-cast DATE|TIMESTAMP` in `agnes admin metrics approval-preview` and `"time_column_cast"` in the contract file of `agnes admin metrics approve`). Every number from such a metric then also counts the rows whose time value cannot be converted: while any remain, the number is shown as unverified (`invalid_time_values`) rather than silently leaving those rows out, and the approval preview and the certified query coupling report the count to the owner or an admin. In the editor the count follows the time column, conversion, predicates, dimensions and grains you have typed, not only the metric's stored values; from the terminal, `agnes admin metrics approval-preview <metric> --draft draft.json` checks a draft the same way. If the preview says the column metadata is not available, refresh the table's profile and preview again.

The predicates are prefilled from the metric's filters and can be incomplete, so compare them with the canonical SQL, tick **I compared the required predicates with the canonical SQL** and then approve. With no dimensions, no breakdowns are approved; with no grains, no time breakdown is approved. The approval certifies this contract's calculation, not arbitrary SQL and not the quality of the data. If the metric changes while you are reviewing, you are shown what changed and must confirm again. **Revoke approval** withdraws every active approval of the metric. The owner or an admin can also tick **Refresh when a reader opens a report**: reports with verified numbers from this metric then refresh just those numbers when a reader opens them and they are older than the report's refresh interval. The owner or an admin also chooses which approved dimensions readers may filter report numbers by, and whether they may narrow the time range. These settings do not change the approval, and anyone can see whether they are on. Changing or removing a metric's owner keeps its existing approvals. On an instance without the Postgres app-state backend the list still works, but approvals show as unavailable.

### Coupling a metric to a certified query

A metric can be checked against a certified query. The owner or an admin couples an approved metric to a certified query with `agnes admin metrics reference <metric> --certified-query <slug> --from <date> --to <date>`: the metric's approved contract is run for that period (the end date is excluded) as the query's owner and its value is compared with the certified result, within the certification's tolerance. The certified result must be a single value in a column named `value`. A difference is refused and shows the numbers, and the same check runs again every time the metric is approved. A NULL matches only a NULL, and an empty result matches only an expected empty result.

The metric's page and `metric_get` show the link and the last comparison. The link shows **lapsed** when the certified query was deleted, its certification was revoked, went stale or was replaced, or its scheduled check failed; the approval itself stays in force, so treat the number as unchecked until the query is certified again. Remove the coupling with `--remove`. The label a certified query carries in its own metric field is informational and does not couple anything.

### Certified queries

A **certified query** is a ready-made, parameterised SELECT that answers one business question, such as "revenue by country for a given month". Its owner has run it with a reference set of parameters and confirmed that the result matches an expected result. Agents and people can then reuse the query instead of writing their own.

A certified query shows one of three states:

- **certified**: the newest certification was made for the query as it is today, run as its current owner.
- **stale**: it was certified, but the SQL, the parameters, the inputs or the owner has changed since. Treat its results as unverified until the owner certifies it again.
- **uncertified**: nobody has certified it.

A query that an artifact uses, or that has inputs from MCP tools, is also re-run every day as its owner and compared with the expected result. `agnes certified-query show <slug>` prints the outcome as the daily check: `healthy`, `missing` (not checked yet) or `lapsed` (the result no longer matches, the run failed, the last check is older than 26 hours, or the certification was revoked or went stale). The owner gets a notification when the check starts failing and when it passes again. An admin can run the check right away with `agnes certified-query check <slug>`. The query's page in the web app shows the outcome and time of the last check and the **Next scheduled sweep**; for a query that no artifact uses and that has no inputs it says the query is not checked automatically. The sweep runs once a day at the time an admin sets as `certified_queries.check_time` in [Instance settings](/admin/server-config) (HH:MM, UTC, default 02:30). Moving the time later can leave a check overdue, and so the query lapsed, until the sweep next runs.

You only see queries whose every table you can read. List them with `agnes certified-query list` and read one with `agnes certified-query show <slug>`; agents use the `certified_queries_list` and `certified_query_get` tools.

To get a certified query's number, run it: `agnes certified-query run <slug> --param date_from=2026-01-01 --param date_to=2026-07-01` prints its rows, with `--json` the whole answer, and agents, in a local workspace or in chat, use the `certified_query_run` tool, which needs no approval in chat. The query runs on the server as you, with your own access to its tables, so you see through it only what you may see yourself; you choose only the parameter values and its SQL is never changed. When an access policy limits which rows of a table you may read, the run says so (`row_scope` in `--json` and in the tool's answer, a `[scope]` line in the terminal): the number is then your slice of the data, not the organization-wide figure that was certified. A run works in any state and says whether the query is certified and whether its last daily check passed, so treat a `stale` or `uncertified` answer as unverified. It returns at most the number of rows an admin sets as `certified_queries.run_max_rows` in [Instance settings](/admin/server-config) (default 1000) and says when the rest was cut off. Anyone who can read the tables can create a query with `agnes certified-query create`. An admin assigns the owner (`agnes certified-query owner`), and only the owner or an admin can edit, certify (`agnes certified-query certify`), revoke or delete it.

A certified query's title must contain at least one visible character. Leading and trailing whitespace is removed when you create or edit the title.

Placeholders are written `$name` and are declared with a type (`string`, `int`, `float`, `bool` or `date`) and optional allowed values or a range. A placeholder can stand only for a value: in a comparison, an IN list, a BETWEEN bound or a function argument, never for a table, column or sort order. Certifying runs the query as its owner, never as the admin who certifies, so the reference result is what the owner is allowed to see. The check compares column names and order, treats NULL as equal only to NULL, compares numeric columns as exact decimals within an optional tolerance, and compares rows in order only when the query ends in an ORDER BY. A tolerance on a result of several rows therefore needs an ORDER BY. A certification vouches for the query's result on the reference run, not for the quality of the underlying data.

#### Inputs from MCP tools

When an admin has turned on `certified_query_mcp_inputs`, a certified query can also read data from a connected MCP source, such as monthly customer counts from a CRM tool. You declare each tool call as an **input** next to the SQL: the source, the tool, its arguments and the typed columns its rows become, written the same way as a fetch in an Artifact's live data. The SQL then reads the input by its name, like a table, and can join it with registered tables:

```json
[{"name": "crm_mrr", "source": "Keboola_CRM", "tool": "crm_get_mrr",
  "arguments": {"view": "series", "date_from": "$date_from", "date_to": "$date_to"},
  "rows_path": "series.total",
  "columns": [{"name": "month", "path": "month", "type": "VARCHAR"},
              {"name": "new_accounts", "path": "movements.net_new.accounts", "type": "BIGINT"}]}]
```

For money, declare the column as `DECIMAL(p,s)`, for example `{"name": "mrr", "path": "mrr", "type": "DECIMAL(18,2)"}`: `p` is the total number of digits (1 to 38) and `s` the digits after the decimal point, written without spaces. An amount the source sends as text (`"990691.91"`) is then kept exactly, and so is an amount sent as a number of up to 15 digits in total; a longer amount must be sent as text, because a number that long can lose its last digits before {{ brand }} reads it. So a sum is the same on every run and can be certified against an exact expected value with no tolerance. A `DOUBLE` column cannot promise that. An amount with more decimals than `s` is an error (`input_type_mismatch`), never rounded.

An argument that is exactly `"$name"` takes the value of that declared parameter; a parameter used only there still counts as used. Save the list in a file and pass it with `agnes certified-query create --inputs-file inputs.json` or `agnes certified-query update <slug> --inputs-file inputs.json` (an empty list `[]` removes the inputs). `agnes certified-query show` prints them, and agents see them in `certified_query_get`.

An input is accepted only for a read-only tool of a source where each person signs in with their own account, and only when you yourself may call that tool and have signed in to the source; the arguments must match what the tool accepts. An input may not have the name of a registered table. Inputs are part of the query's definition, so changing them makes a certification stale. An input name in the SQL means the input only when it is written alone, without a schema or catalog in front of it.

When the owner certifies a query with inputs, {{ brand }} calls each tool as the owner, with the owner's own sign-in to the source, builds the input's table, runs the SQL and compares the result with the expected one. The daily check does the same every day as the owner the query was certified for, so it notices when the numbers in the source system change; the owner does not need to be signed in to {{ brand }} at the time. The calls count against the instance's limits for MCP tool fetches (`artifacts.limits.max_fetch_*`), and a run may take as long as `artifacts.limits.query_timeout_s`. A number is never computed from part of an input: when a call fails, is refused or throttled, runs out of time or of the daily call budget, returns more rows or data than allowed, stops at its page limit, says its own answer is incomplete or returns a value of the wrong type, certifying stops with an error that names the input (for example `input_needs_connection` when the owner has not signed in to the source, with a link to connect), and the daily check records an error with the same code and notifies the owner. A query with inputs cannot run on a remote engine such as Databricks or BigQuery or read {{ brand }}'s internal tables (`inputs_not_local`).

Three things keep a query with inputs steady from day to day:

- **Waiting when the source says "slow down".** When a tool answers that there are too many requests and says how long to wait, {{ brand }} waits that long and calls again, as long as the wait ends within the time allowed for the run. Only when the source gives no wait, or the wait is too long, the run stops with `input_throttled`.
- **A column that disappears is an error.** If a declared column is in none of the rows the tool returned, for example because its path is mistyped or the source renamed the field, certifying and the daily check stop with `input_column_missing` and name the input and the column, instead of computing a number from empty values. A column that is there but empty in every row is loaded as empty values. When you run the query yourself with other parameters, a column that no returned row has does not stop the run, because many tools leave out a field that is empty: the column is loaded as empty values and the answer names it (`Input <name>: no row had <columns>`), and a number computed from it is not the certified one.
- **You can see whether the source data changed.** A certification remembers, for each input, how many rows it read and a fingerprint of them. Every daily check compares its own rows with that, and `agnes certified-query show <slug>` prints `Inputs changed since certification: <names>` when an input differs. So when a check fails you know where to look: an input that changed points to the source system, no changed input points to the SQL or a registered table. A changed input alone never fails a check; only the result does. A query certified before this was added shows it after it is certified again.

When you run a query with inputs, with `agnes certified-query run` or the `certified_query_run` tool, {{ brand }} calls each tool as you, with your own tool permissions and your own sign-in to the source, never the owner's or anyone else's, so you see only what the source shows you. Every run calls the tools again, and the answer lists for each input how many rows and pages it read and when. If you have not signed in to the source, the run stops with `input_needs_connection` and a link to connect your account; any other failed, refused or incomplete call stops it with the error that names the input, and you get no rows. Copying the SQL of such a query does not work, because only a run reads its inputs. While `certified_query_mcp_inputs` is off, running a query with inputs is refused; queries without inputs run as usual.

#### In the web app

Open the **Certified queries** tab of the Semantic layer ([certified queries](/certified-queries)) to see every query you can read with its linked metric, owner, state and certification time. Search by title, slug, question or metric, narrow the list by **Owner** (All, Mine) and **State** (All, Certified, Stale, Not certified), and use **Load more** to see further queries. Click a query to open it: the **Definition** section shows the question, the SQL, the parameters and a link to its metric, and the **Certification** section shows the state and, for the owner or an admin, the saved reference run. A metric's own page lists the certified queries linked to it.

The owner or an admin can certify the query from its page: type a reference value for each parameter, paste the expected result as JSON in the form `{"columns": ["revenue"], "rows": [[1250]]}`, optionally set an allowed difference, either absolute or as a percentage (1 means 1%; when both are set the larger allowance applies), tick **I reviewed the SQL and the parameters of this query** and press **Certify**. If the result does not match, the page shows which cells or rows differ; if the query cannot run as its owner, it says so. If the query changed while you were reviewing it, your draft is kept and you must review and certify again. **Revoke certification** withdraws every active certification and asks for a reason. An admin assigns or removes the owner on the same page; a query without an owner cannot be certified.

A certification reference run needs the complete query result. If it hits the server row ceiling or answer
size cap, the error names the setting and value so you can narrow the query. A reference run also has a fixed
1,000-row limit, even if an admin raises the server ceiling.

A report that uses a certified query shows its numbers as verified only while they are recent. To keep them fresh, the owner or an admin ticks **Refresh when a reader opens a report** in the **Refresh policy** section of the query's page, or runs `agnes certified-query refresh-policy <query> --refresh-on-open` (`--no-refresh-on-open` turns it off; `agnes certified-query show` prints the setting). When a reader opens a report, the entries that use this query are then recomputed once they are older than the report's refresh interval. This happens only while the certification is current and its daily check is healthy; a revoked, stale or overdue certification is never refreshed, and the setting does not change the certification.

### Requesting certification

If a metric has no approval, or you need a number that no metric or certified query covers, ask for it to be certified. Open the metric in the metric catalog and choose **Request certification**, or run `agnes certification-request suggest "<words>"` to see what already matches and `agnes certification-request file "<question>"` to file a request. Agents can file one for you with the `certification_request_suggest` and `certification_request_file` tools; they only ask, a person decides.

You can attach the number you expect (at most 500 characters), and a request filed from an artifact remembers which artifact and query prompted it. In a report, open *Check numbers* from the document menu and choose **Request certification** beside a number that is not verified; the form opens in {{ brand }} with the report already filled in, asks you to confirm what should be certified (the metric or certified query behind the number, another one, or a new metric you describe) and shows when someone has already asked, so your request becomes a vote. Never put real result values in the request. If an open request already covers the same metric or description, your request is added to it as a vote instead of creating a second one, and `agnes certification-request vote <id>` does the same on its own.

An admin works the queue under **Certification requests** in the metric catalog, where each request shows a short id and a link to the artifact that reported it, or with `agnes certification-request list`, and resolves each request as an approved metric, a certified query, a duplicate of another request or declined. You are notified when a request you filed or voted for is resolved.

### Building a semantic model

Open [New semantic model](/semantic-layer/new) to build a model with the agent. Describe what the model should answer and the agent fills in a draft beside the conversation: the datasets it reads and the metrics it defines. You can edit the draft by hand at any point, and nothing is saved until you press the button in the page header.

A model cannot be named `new`, because [New semantic model](/semantic-layer/new) is the page for building one; saving a model with that name is refused, so give it another name.

- **Admins publish.** **Publish** makes the model live at once. Right after it is published, **Link to a Data Package** attaches the model to a package, so everyone who gets that package also gets the model's definitions.
- **Everyone else submits for review.** **Submit for review** files the model in the review queue, and an admin publishes it. When the review queue is turned off on your instance, the page says so and you can ask an admin to author the model for you.

If you leave the page with an unsaved draft, {{ brand }} asks before discarding it.

Admins can also start from the [semantic coverage report](/admin/semantic-layer?tab=coverage). Its **Add a metric**, **Add glossary terms** and **Author a model** actions open the same model builder, even when Studio is turned off. The builder writes datasets and metrics, but it does not bind a metric to a registered table or add glossary terms, so a model published from it does not close a **Metrics** or **Glossary** gap in the report.

### Importing a model from another tool

Admins can upload a semantic model written in the Apache Ossie format, for example one converted from Power BI. When your instance has Ossie 0.3.0 turned on under **Accept Ossie 0.3.0 semantic models** in server config, models written in version `0.3.0.dev0` are accepted alongside the older `0.2.0.dev0` ones, which keep working as before. A model with any other version is refused, and the message names the versions your instance accepts and the one the model declares.

A metric written in a language {{ brand }} cannot run itself, such as DAX, is kept and shown as a readable definition. It is never run as a query, so an answer never rests on a metric that was only described. When you ask for the number behind such a metric, {{ brand }} shows you the definition and says it cannot calculate it, and it never answers with 0 or an empty result.

Admins can also add a Power BI model directly: with Ossie 0.3.0 turned on, a `model.bim` file, or a Power BI project folder in TMDL format (from a git repository or uploaded), becomes a semantic model with its tables, columns, measures and active relationships. Pick the format when you add a semantic source. Roles, including row-level security, perspectives, hierarchies and partitions are kept next to the model but are not applied, so {{ brand }} does not enforce a Power BI role on anyone's answer.

The web form shows the Power BI formats only when Ossie 0.3.0 is on. The admin API can register Power BI sources while the switch is off, but they cannot sync until you turn it on.

### Glossary terms

A glossary term is a short, authoritative definition of a business word. When your question uses such a word, the agent looks it up before writing a query, so "active customer" means the same thing in your answer as it does in everyone else's.

## Getting answers that use the definitions

The agent checks for registered metrics and glossary terms on its own. You still get the most reliable answers by being explicit:

- **Name the metric.** *"What was MRR last quarter, using our registered MRR definition?"*
- **Ask what the definition is first** when you're unsure: *"How do we define net revenue retention? Show me the definition before calculating."*
- **Ask for the breakdown by name** when a metric has variants: *"Use the by-region variant of gross margin."*
- **Say when you want something different.** If you need a custom version, such as revenue including trials, say so. The agent should then tell you where it departed from the standard definition.

If a term isn't defined anywhere, the agent should tell you so or ask what you mean, not guess. If you agree on a definition during the conversation, the agent can offer to submit it so it's recorded for everyone. An admin's submission takes effect straight away. Anyone else's goes to an admin for review.

### Check the sources on an answer

In the web chat, an answer that contains figures shows a **Sources** row listing the tables, metrics, glossary terms, documents and corporate-memory items it relied on. Click a source to see its details. A source that nothing in the answer actually ran on is marked as unverified. If the row says **none declared**, the answer named no source for its figures.

Some answers also show an **Assumptions** toggle next to the sources, with the choices made along the way, such as treating "this year" as "up to today". An assumption marked **on own judgment** is one that nothing in your question, the definitions or the data decided. Read these before sharing a number.

## When an answer looks wrong

You're usually the first person to notice when a number doesn't make sense, so it's worth telling someone. Flagging it is how definitions get fixed.

- **In chat, ask the agent to flag it.** For example: *"This churn number looks too high. Please flag it as a semantic-layer issue."* The agent files a report with your question, the SQL and the metric it used, and your comment. The agent may also offer to flag an answer it couldn't fully back up. It asks you first and never files silently.
- **From the command line**, file the same report yourself:

  ```bash
  agnes semantic-model feedback submit "What was churn in March?" \
      --metric churn/monthly_churn --comment "Counts paused accounts as churned"
  ```

This kind of reporting isn't available on every instance. If it's missing on yours, the agent or the CLI will tell you. Admins review these reports and fix the definition, the data or the documentation. Only the question is required, so report it even if you can't say exactly what's wrong. A concept that has no definition at all is exactly the kind of gap admins want to hear about. Where a semantic model is kept in another system, admins on some instances can also add a reviewed caveat or correction to it in {{ brand }}, see [Verified caveats and corrections in semantic models](/documentation/semantic-annotations).

### If you own a metric

When an admin has turned on metric governance, what concerns a metric with an owner goes to that owner instead of the admins: proposed changes to its definition that apply to the whole organization, reports that it gave a wrong answer, and source gaps that describe a fix someone must make to the data or documents behind it. You get one notification per metric in your [Inbox](/documentation/notifications), and it opens the metric.

- **See what waits on you** in the **Waiting on you** section at the top of the metric's page in the [metric catalog](/metric-catalog), shown only to you and to admins while something waits, or with `agnes metrics waiting <metric_id>`.
- **Decide a proposed change** by opening it from that list: you can approve it, editing the new text if needed, or reject it, the same way an admin does. You see how much evidence there is, from how many people and when, and which kinds of signal it came from, but not the conversations themselves, which belong to other people. Admins see the full evidence.
- **Deal with a fix to make**, a source gap that names your metric: open it from that list (a gap that came from a memory domain you can't read stays with the admins and isn't listed), make the fix in the data or the document it describes, then dismiss it with a note on what you did. It never becomes company memory.
- **Resolve a report** once you have dealt with it: choose **Resolve** beside it and say what you did, or run `agnes metrics reports resolve <id> --note "<what you did>"`. Your note is kept on the report.

A proposed change that applies only to one agent or group stays with the admins, and so does anything about a metric without an owner. Every decision is yours to make; nothing is approved automatically on your behalf.

For problems that aren't about definitions, such as a query that fails or a feature that doesn't work, see [Troubleshooting and getting help](/documentation/troubleshooting).

## Best practices

- **Look before you calculate.** Check the **All metrics** tab on the [Semantic layer](/semantic-layer?tab=all_metrics) page before building a KPI from scratch. It probably already exists.
- **Use the agreed words.** If the glossary calls it an "active account", use that phrase. Synonyms are matched, but exact terms are clearest.
- **Keep the period explicit.** "Q2 2026" is better than "last quarter". For an open period like "this year", the agent counts up to today unless you say otherwise.
- **Read the Notes.** Caveats in a metric's notes, such as excluded segments or late-arriving data, often explain a surprising number.
- **Don't paste a definition into every chat.** If you keep repeating a rule, it belongs in the definitions or in shared knowledge. Ask your admin, or state the rule clearly in a chat so it can be proposed for shared knowledge. See [Knowledge and memory](/documentation/corporate-memory).
- **Flag, don't work around.** If a definition is wrong, report it rather than quietly using your own version. Everyone else is still getting the wrong number.

## From the command line

With the {{ brand }} CLI (see [The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)):

```bash
agnes catalog --metrics                      # list registered metrics and categories
agnes catalog --metrics --show revenue/mrr   # one metric's SQL, rules and notes
agnes glossary search "active customer"      # what a business term means here
agnes search "retention"                     # search metrics, glossary, tables and documents together
```
