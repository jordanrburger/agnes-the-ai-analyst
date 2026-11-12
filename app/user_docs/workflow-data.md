---
title: Data for workflow agents
summary: Give a workflow's agent a fixed query over your tables or a search over a collection, and see how the data is pinned and disclosed.
section: Building with Agnes
order: 41
requires: workflow_data_reads
---

An agent step in a [workflow](/documentation/workflows) has no data tools of its
own. When it needs {{ brand }} data, a step before it reads the data and hands
it over as the agent step's `input`. Two actions do the reading.

## Run a fixed query

`agnes.query` runs one SELECT that you write in the workflow:

```yaml
- orders:
    call: agnes.query
    input:
      sql: "select region, sum(amount) as total from orders group by region"
- analyst:
    agent: $bindings.analyst
    task: "Which region needs attention this week?"
    input: {orders: $orders.output.rows}
    output_schema: {summary: string}
```

- The query is part of the workflow. It cannot take a value from another step or
  from an agent's answer, and a statement that changes anything is refused when
  you save.
- It runs as you, the workflow's owner, with exactly the access you have when you
  query yourself: tables you cannot read, row filters and the usual size limits
  all apply.
- The answer has `columns`, `rows`, `row_count`, `truncated` and `sources`. At
  most 1000 rows and 2 MB come back; `truncated` tells you when something was
  cut.
- A test run runs the query for real, since it only reads.

For BigQuery tables, write full dataset paths, such as `` `project.dataset.table` ``, and use `UNNEST` to open
an array column. A bare table name, a `WITH` clause or an array join without `UNNEST` is refused when you check the
workflow.

## Search a collection

`agnes.search_collection` searches one collection. The collection is a
`collection` binding, so it is fixed when the workflow is activated and never
chosen by a step:

```yaml
bindings:
  notes: {collection: "<collection id>"}
do:
  - background:
      call: agnes.search_collection
      input: {collection: $bindings.notes, query: "pricing changes", top_k: 5}
```

`query` can be written in the workflow or come from an earlier step's output.
`top_k` is 1 to 20. A collection whose text you may not read returns no
passages.

## What the check pins

When you check a workflow for activation, {{ brand }} identifies every table a
query reads and checks that you can read it. Activation fixes that list. If a
table is dropped and registered again, or a name starts to mean another table,
the step refuses to run until you activate the workflow again. A collection
binding is checked and fixed the same way.

## What you acknowledge

Each table or collection a workflow reads counts as a source, and every place the
workflow writes to (a Slack channel, a Linear issue, an artifact) may then show
data from it. You acknowledge each of these pairs when you activate. A query
whose tables cannot be identified at that moment blocks the places it could
reach. When the place is an artifact you can open, the dialog and the readiness
check name it by its title and id; if you cannot open it, you see only the id.

## Tips

- Keep the query narrow: select the columns and rows the agent needs, so the
  answer stays well inside the size limit.
- Name a collection or table you control. If its owner later removes your access,
  the step stops with a message instead of reading less data silently.
