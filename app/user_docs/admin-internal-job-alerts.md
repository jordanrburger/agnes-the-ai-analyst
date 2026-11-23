---
title: "Admin guide: alerts from internal jobs"
summary: Which background jobs tell admins in the Inbox when they fail, what the alert says, and when it closes.
section: For admins
order: 56
audience: admin
---

{{ brand }} runs background jobs that keep its knowledge and memory up to date.
When one of these jobs fails, every admin gets one item in the Inbox. The item
closes by itself on the job's next successful run.

## Which jobs alert

- Knowledge packaging (every 15 minutes)
- Knowledge digests (every 30 minutes)
- Memory improvement, memory checks and memory rechecks
- Memory questions to people (daily)
- Knowledge repository relabel sweep (every 15 minutes)
- Collection embedding backfill (every 15 minutes)
- Knowledge graph record reconcile (hourly)

## What counts as a failure

- **The last run failed.** The job stopped with an error, or its worker was
  lost on the last attempt. A job that retries alerts only when its last
  attempt fails. The item shows the start of the error.
- **The last run finished with errors.** The job ended, but reported errors
  for part of its work. The item lists them. These count:
  - a collection that could not be packaged;
  - a digest that could not be regenerated or came back empty;
  - a record kind of the knowledge graph whose source could not be read, or
    that stopped early;
  - a conversation memory improvement could not process;
  - a proposal check that could not run;
  - a check that could not be drafted.

These do not count:
- A digest deferred to the next pass because the pass ran out of time or
  budget.
- A memory item that fails its check. That is a result about the item, not a
  failure of the job.
- A run skipped because another run of the same job is busy. It changes
  nothing: an open item stays open.

A job that fails in a different way on its next run keeps the same item, with
the new details.

## How it behaves

- One item per job, however often it fails, until a run succeeds.
- When a run succeeds, the item is marked resolved for every admin.
- If an alert webhook is set for service problems, a new item is also posted
  there once.
- A run that ends while {{ brand }} is restarting is not reported, whether it
  failed or succeeded. A job that keeps failing is reported by its next
  scheduled run. That is minutes later for most jobs, an hour for the hourly
  ones, and up to a day for memory questions to people.

Postgres only.
