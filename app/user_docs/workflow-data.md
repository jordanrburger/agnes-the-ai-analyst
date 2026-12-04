---
title: Data for workflow agents
summary: Let a workflow's agent query the tables and search the collections you name, or hand it a fixed query, and see how the data is pinned and disclosed.
section: Building with {{ brand }}
order: 41
requires: agent_workflows
---

An agent step in a [workflow](/documentation/workflows) can read {{ brand }}
data itself: you name the tables and collections it may use, and the agent
writes its own queries against only those. When a result must stay the same
from run to run, a step before the agent can instead run a fixed query and hand
the result over as the agent step's `input`.

## Let the agent read the data

In the step panel, under **What the agent may use**, open **{{ brand }} data** and pick
the tables and collections the agent may read. A file you uploaded in the
Library is listed by its name. In YAML it is the step's `data`:

```yaml
- find_part:
    agent: $bindings.support
    task: "Find the part the customer asks about: $run.input.question"
    data:
      tables: [parts, stock]
      collections: [$bindings.manuals]
    output_schema: {part: string, in_stock: boolean}
```

- The agent writes one read-only SELECT at a time, so it can narrow the data by
  the run's own values, such as the customer id from the form.
- Every query runs as you, the workflow's owner, with the access you have when
  you query yourself: tables you cannot read, row filters and size limits apply.
  A query that reads a table the step does not name is refused, and the agent is
  told why.
- For a collection the agent can search it and read a file from it.
- **Queries** and **Rows** limit what one run of the step may read: by default
  20 queries and searches and 5,000 rows in total. Change them for the step
  when it needs more or should read less (`budget.queries`, `budget.rows`).
- The run page lists every query, search and read the agent ran, with its
  tables or collection and how many rows came back, under **Data the agent
  read**.
- A service workflow's agent steps cannot name data yet; read it with a fixed
  query there.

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
- In the diagram editor, **Insert a table…** above the query picks a table you
  can read by its name, including one made from a file you uploaded to the
  Library, and writes its quoted name into the SQL. An empty query starts as
  `SELECT * FROM` the table. **Tables it reads** under the query names the
  tables the SQL reads.
- The run page shows what the query read under **Data the query read**: how
  many rows came back and the first 20 as a table. **Show the step output**
  holds the whole answer.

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
query reads, and every table an agent step names, and checks that you can read
it. Activation fixes that list. If a
table is dropped and registered again, or a name starts to mean another table,
the step refuses to run until you activate the workflow again. A collection
binding is checked and fixed the same way.

## What you acknowledge

Each table or collection a workflow reads counts as a source, and every place the
workflow writes to (a Slack channel, a Linear issue, an artifact) may then show
data from it. When you activate, you acknowledge each place once: the dialog lists
every source whose data may land there, tables by their name (a table made from an
uploaded file by the file's name, with its id when two have the same name). A
workflow that reads four tables and writes to two artifacts asks for two ticks.
The acknowledgement covers exactly the sources listed: if a later version adds a
table that can reach a place you already acknowledged, activating asks about that
place again. A query whose tables cannot be identified at that moment blocks the
places it could reach. When the place is an artifact you can open, the dialog and
the readiness check name it by its title and id; if you cannot open it, you see
only the id.

## Tips

- Prefer naming the tables on the agent step to pasting a whole table into its
  input: the agent reads only what it needs, and a large table still fits.
- Keep a fixed query narrow: select the columns and rows the agent needs, so the
  answer stays well inside the size limit.
- Name a collection or table you control. If its owner later removes your access,
  the step stops with a message instead of reading less data silently.
