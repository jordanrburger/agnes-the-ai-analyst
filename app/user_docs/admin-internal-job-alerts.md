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
  for part of its work, such as a collection it could not package or a digest
  it could not regenerate. The item shows the first error.

A run that is skipped because another run of the same job is busy changes
nothing: an open item stays open.

## How it behaves

- One item per job, however often it fails, until a run succeeds.
- When a run succeeds, the item is marked resolved for every admin.
- If an alert webhook is set for service problems, a new item is also posted
  there once.

Postgres only.
