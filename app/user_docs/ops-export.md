---
title: Ops export
summary: What {{ brand }} sends once a day to the Storage bucket the operator set up, what is in it, and how an administrator stops it.
section: Help and privacy
order: 13
requires: ops_export
---

The ops export is turned on for this instance. Once a day {{ brand }} computes
operating numbers about the instance and writes them to one Keboola Storage bucket that the operator chose, so the people
who run the instance can see how it is doing: LLM spend and errors, sessions,
tool and action counts, extraction runs, issue counts, counts of people, and the
health of the company-memory loop. The daily run starts between 00:10 and
about 02:10 UTC, so the previous day is complete when it is sent. For everything else {{ brand }} keeps about
your work, see [Privacy and your data](/documentation/privacy-and-your-data).

## What is sent

- **Totals per day** for the last days (a week on a normal run and on the first
  run, up to 90 days after a gap), for example calls, tokens, cost, sessions,
  tool calls and errors. An administrator sends older days on purpose with
  `agnes admin ops-export run --days`. Among them, while Brain definitions are measured,
  how many analysed conversations got a Brain definition that applied and how
  many of those used it and were accepted, by kind of definition; never which
  definition or whose conversation.
- **A few lists of recent rows**, one row each, with opaque ids only: recent LLM
  calls and errors, sessions, audit errors, signals, proposals, memory items and
  checks. Also the newest 2,000 chat turns (start, end, duration, how each ended,
  call counts, cost, the model and the token counts) and, for the newest 200 failed calls, the turn and session
  each ran in, how many calls of the same purpose that turn made and how many
  later succeeded. Turns of private conversations are left out; a failed call in
  one keeps its id and time but loses its link to the turn. Calls for a person's own
  memory and for standing-instruction capture are left out. They cover the same last days as the totals, so the first run sends a
  week of rows too, not the whole retention. An administrator can turn the lists
  off with `include_recent`; the daily totals and the daily snapshots below, the
  feature switches included, are still sent.
- **Spend per person**, one row per day, account, workload and model: calls, the four token
  counts and cost, in the table `llm_user_daily`; the newest 2,000 recent LLM calls also
  carry the account id of the person who made the call. Both cover human accounts only, never
  service accounts or calls made by the system.
- **Daily spend cap refusals**: each time a person's message is refused because their daily
  spend cap was reached, one row with the time, the account id, the cap, the amount spent
  that day, the surface (web, Slack, Teams, ...) and the chat engine, in the table
  `cap_refusals_recent` (the newest 2,000 rows).
- **One row of state per day**: the {{ brand }} version and build, whether the
  instance reports itself healthy, and counts of accounts and active people.
- **The chat settings**, one row per day: the chat engine and provider, the daily spend
  cap per person, the hourly message limit and whether the Copilot engine is on. These
  are the values configured on the instance; an engine or provider that is not one the
  instance supports is sent as `invalid`, never as the text configured; a setting
  changed since the gateway last started can show here before it applies.
- **The feature switches**, one row per switch per day: its name, whether it is on (or
  which option or number it is set to), its default and where the value comes from (the
  admin settings, the instance configuration file, an environment variable, another
  setting it follows such as the experience preset, or the default). These are the
  configured values as the instance resolves them; a switch that applies on restart can
  show here before it applies. A setting the instance can resolve but not use shows as
  the value it falls back to, and a setting it cannot read at all (for example a broken
  chat section) fails the whole switch snapshot for that run; the few switches read without that check send `invalid` instead of a
  value outside their options, never the text configured. When an instance is upgraded
  during the day, read only the rows with the newest capture time for that instance and
  day, because a switch the upgrade removed keeps its earlier row; that is the latest
  successful capture, so check the export status for a failed run after the upgrade. Switch values only, no
  other setting.
- **The model routing snapshot**, while model routing is on: the model each tier
  resolves to and, for each workload and purpose seen in the last 30 days or
  configured explicitly, its model, cascade model, why it was chosen and counts of
  format-check failures and of successful calls on the current cascade model.
- **The size of the knowledge graph**, one row per day: the totals of nodes, edges and
  claims, the number of documents that gave a claim, and whether the graph is on (the
  counts are zero while it is off), and whether the instance has an ontology: the number
  of ontology models, of entity types and of relationship types, and a 16-character
  fingerprint of the rendered ontology with the extraction prompt, which changes when
  either changes. No name, type name or description.
- **How much of the documents the graph read**, one row per day: the number of indexed documents that come from a
  connected source, how many of them have an extraction record, how many gave at least one claim, and the totals of
  extraction units, flagged units, table rows read, rows with a verbatim quote, rows tied to an entity and documents
  that needed the second pass. Counts only, and a document read again counts once. These are counts, not a measure
  of coverage: the share of documents with claims is not a coverage rate, because the total includes documents that
  carry nothing to extract. The measured coverage rates will be added when they exist.
- **How long a source takes to onboard**, one row per kind of source connection (for example `sharepoint` or
  `bigquery`): when the first connection of that kind was created, when its first successful extraction run
  started and finished, when the first claim appeared in the collections its connections route into (only
  SharePoint connections name collections, so other kinds leave it empty), when anyone first used the graph at or
  after the connection was created (a search, neighbours, claims, edges or an aggregate; not an ingest), and how many configuration changes people made between the connection and that
  first use (or until now when there has been none yet). The configuration changes are the ones of the change
  events table, made by people and not by service accounts. Timestamps and one count; no connection, collection or
  person name. A step that has not happened is empty. Only the first successful extraction run of a connection counts, not the shards it starts, and only claims written after the connection was created. The audit log is pruned after `audit.retention_days` (365 by default), so for a connection older than that the first use and the count of changes can be missing or later than they were. The time that the customer, a field engineer and a developer
  spend is not in any system and is not exported.
- **Graph search outcome**, one row per day for the last 90 days: how many searches ran,
  how many found nothing, the median and the 95th percentile of the number of results,
  and the number of people who searched, as a count. It covers searches made through the
  web app, the CLI, the REST API and an AI client over MCP, and only those that recorded
  their result count (since about 2 November 2026 for the first three, since the release
  that added MCP recording for the last). No query text and no filter.
- **Product events**, unless `ops_export.include_product_events` is turned off (it is on
  by default), only while product events are on and no receiver endpoint is
  set: one row per event, with its time, name, client, tool name, outcome and the
  kind of actor, to the table `agnes_event`. A person appears only as a one-way
  hash of their e-mail address plus the e-mail domain, and `product_events.include_person`
  removes even those. See [Privacy and your data](/documentation/privacy-and-your-data).
- **The name of this instance**, on every row, so rows of different instances
  stay apart.

## What never leaves the instance

- No prompt, answer, message, title, comment, query, file name or document.
- No e-mail address and no person's name. The account id (the instance's internal id
  of a person, which is not their e-mail address) leaves only in the spend and cap
  refusal tables above; it can be matched by anyone who holds the instance's list of
  accounts. Elsewhere counts of people are counts, never a list. The hashed person id of
  product events described above cannot be read back, but it can be matched by anyone
  who holds the instance's list of e-mail addresses.
- No credential. The Storage token is stored encrypted and is never shown,
  logged or sent anywhere except to the Storage service as its own sign-in.

Opaque ids in the recent lists can be matched against logs the operator holds, so
"no e-mail address" does not mean "cannot be linked". On an instance with one active
person, a day's totals are that person's numbers.

## Where it goes

Only to the Storage address your administrators or the operator entered, over
HTTPS, and to the import service of the same Storage stack. Nothing else is
contacted. The export runs on the server, not on your computer, once the instance has been
provisioned: by the operator's provisioning call, or by `agnes admin ops-export
setup` on an instance the operator cannot reach. Switching it on by hand is not
enough to start it.

## How an administrator sees and stops it

The export is a switch and a few settings under `ops_export` in
[Instance settings](/admin/server-config): the Storage address, the bucket, the
Storage project id (needed with a personal access token), the name the instance uses, how often it runs and how many days each run re-sends.
The Storage token is set with the commands below, never typed into the settings.

```bash
agnes admin ops-export status
agnes admin ops-export run --days 90
agnes admin ops-export token clear
```

- `status` shows whether the export is on, the Storage host, when it last ran and
  last succeeded, how many runs in a row failed, and the outcome of each table.
- `run` starts a run now. `--days` re-sends that many days of the daily tables and the recent rows.
- `token set` stores a new token; `token clear` removes it **and switches the
  export off for good**. Switching the setting off in Instance settings does the
  same. The operator's provisioning never turns an export back on that an
  administrator switched off or whose token an administrator cleared; turning it
  on again is an administrator's decision.
- `setup` configures a destination by hand, once, on an instance the operator
  cannot reach. The Storage address, bucket and the name the instance uses are
  fixed afterwards: only the operator's provisioning call changes them.

The export needs the Postgres app-state backend. On an instance that does not run
it, turning the export on sends nothing.
