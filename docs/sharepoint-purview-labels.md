# SharePoint: keeping files out by Purview sensitivity label (TEAG-1816)

Operator and verification guide for `sharepoint.label_filter`. First release,
built to be diagnostic: before anything is enforced, an admin can see what the
tenant's label read returns for their estate, and every acceptance criterion of
the issue has one command or query that proves it.

## What it does

For every file the crawl would otherwise download (new or changed, never an
unchanged one), the crawl calls
`POST /drives/{drive}/items/{item}/extractSensitivityLabels` once (no body,
`Sites.Selected` is enough) and decides:

| Reading | `audit` | `enforce` |
|---|---|---|
| a listed label id on the file | records `audit_only`, crawls the file | `skip_label`: no download, stored copy removed |
| encrypted, label unreadable, `on_unreadable: skip` | records `audit_only`, crawls the file | `skip_unreadable`: no download, stored copy removed |
| encrypted, `on_unreadable: keep` | crawls the file | crawls the file |
| no label, a label not on the list, file type without label support (`not labelable`) | crawls the file | crawls the file |
| 403, 404, 429 after retries, 5xx, a failed read | records `keep`, crawls the file | `skip_unread`: no download, nothing removed, queued for retry |

The rule under `enforce`: a file with an excluded label is never stored, and a
file whose label could not be read is not stored until it is read. A read that
fails is retried up to three times honouring `Retry-After` inside the call; if
it still fails the file is recorded as `throttled`, `error`, `forbidden` or
`not_found`, not downloaded, and put on the crawl's retry queue like a failed
download, so the next run reads it again. The queue's own bound applies: after
the retry limit the file is given up and stays out until an operator runs
`agnes admin sharepoint extract <cid> --retry-failed`. `audit` never skips a
file. A failed read never fails the crawl. Every reading (not only skipped
ones) is recorded in `sharepoint_label_observations`, one row per file,
holding item id, library (drive) id, outcome, label ids, HTTP status, error
code, latency, extension, size, cTag, eTag and decision. File names and paths
are never stored. A read that fails, and an encrypted file's answer, do not overwrite the label ids, cTag or
size of the last read that worked, and neither counts as a label removal. Whether a label change moved the
cTag is decided and stored at the moment the change is recorded.

Outcomes: `labelled`, `no_label`, `unreadable_encrypted` (415 `notSupported`,
423 codes), `unsupported_type` (415 `unsupportedMediaType`), `forbidden`,
`not_found`, `throttled`, `error`.

A skipped file is removed the way a file deleted at the source is: `delete`
across the scope's collection and every permission-zone collection, its cTag
and retry-queue entries dropped. A purge that fails is logged by exception
name only and counted as not purged. The cleanup still runs and the file is put on the retry queue, so the next
run reads it again and retries the purge; it is never downloaded in the meantime. The crawl report counts every skip in `label_skips`
(excluded label, unreadable file and unread file alike; the split is the
`decision` column of the observations and `skipped_items[].reason_type`, which is
`sensitivity_label` or `label_unread`; item id and drive id, no path).
`label_reads` counts the files read. Label reads share the content crawl's
Graph resource-unit budget and honour its 429 pause.

Limits of the first release, stated so nobody is surprised:

- Only files that reach the download step are read. Files that return earlier
  (over the size cap, unsupported extension, given up as doomed, filtered by
  age, in an excluded subtree) are never read, and an older stored copy of such
  a file is left untouched.
- A stored file whose cTag did not move is not read. A delta resync does not
  re-screen stored files (their cTags are kept); only `force_reprocess`
  ("re-process everything") does. Whether a label change moves the cTag is one
  of the questions the pilot answers (see criterion 6).
- Switching from `off` to `enforce`, or adding a GUID to the list, never sweeps
  files that are already stored; they are screened when they change or on
  `force_reprocess`.
- A file that is not stored (skipped) keeps no cTag record, so a delta resync
  or `force_reprocess` reads it again, one call per skipped file.
- Cost: one POST per new, changed or forced file. A first full crawl or a
  `force_reprocess` of about 360,000 files is about 360,000 POSTs. At the
  measured 0.43 s p50 and a concurrency of 6 that adds about 7 hours of wall
  clock (estimate, not measured at that scale). Size the pilot with
  `max_reads_per_run` in audit first.
- `max_reads_per_run` bounds `audit` only and counts per crawl process; each
  shard of a split crawl has its own counter. In `enforce` it is refused on save
  and ignored when set by hand: a file past the cap would be downloaded unread
  and stay stored.
- Observations are written one upsert per read: measured 1.3 ms per update and
  1.6 ms per insert on a local Postgres (300 calls each, machine under load),
  next to a Graph call that measured 0.43 s at p50. The write runs on the crawl's
  worker thread. Batching would need an end-of-run flush hook in `crawler.py`,
  which may not grow. With the filter off the crawl pays one setting read per
  file that reaches the hook (about 50 microseconds, measured).
- Postgres app-state backend only. Saving `mode` other than `off` on a DuckDB
  instance is refused with 501 `requires_postgres_backend`, and a mode set by
  hand on such an instance is treated as `off`.

## Settings

In `/admin/server-config` (section `sharepoint.label_filter`) or `instance.yaml`;
read on every file, no restart.

```yaml
sharepoint:
  label_filter:
    mode: off                # off | audit | enforce
    excluded_label_ids: []   # label GUIDs
    connection_ids: []       # empty = every connection
    max_reads_per_run: 0     # 0 = unlimited
    on_unreadable: keep      # keep | skip
```

## Pilot, step by step

Use one connection with a few thousand files, ideally one the tenant's IT knows
holds a few labelled and a few encrypted files.

1. Pick the label ids. Ask the tenant's Purview admin, or read them off a known
   labelled file in step 3.
2. Set `mode: audit`, `connection_ids: ["<connection-id>"]`,
   `max_reads_per_run: 200` (audit only), `excluded_label_ids: []` (empty is fine
   for the first look; `audit` records every label it meets).
3. Probe a file you know is labelled, one you know is encrypted, one plain file:

   ```bash
   agnes admin sharepoint labels probe <connection-id> <drive-id> <item-id>
   ```

   It prints outcome, HTTP status, error code, label ids and whether the id is
   on the excluded list. Nothing is stored.
4. Run the crawl with `force_reprocess` so unchanged files reach the hook:

   ```bash
   agnes admin sharepoint extract <connection-id> --force-reprocess
   ```

   At most 200 reads happen. Re-run to read another 200 (files already ingested
   are read again only under `force_reprocess`).
5. Read the overview:

   ```bash
   agnes admin sharepoint labels summary <connection-id>
   agnes admin sharepoint labels items <connection-id> --outcome unreadable_encrypted
   agnes admin sharepoint labels items <connection-id> --outcome labelled --json
   ```

6. Put the labels you want gone into `excluded_label_ids`, keep `mode: audit`,
   run again and check `would skip` in the summary matches what you expect.
7. Switch to `mode: enforce` on that connection, clear `max_reads_per_run` (enforce
   refuses a cap), run with `force_reprocess`, and walk the criteria below.
8. Widen `connection_ids` (or empty it) once the criteria pass.

## Acceptance criteria and how to prove each

Replace `<cid>` with the connection id and `<label>` with a label GUID. SQL runs
against the app-state Postgres.

### 1. A file with an excluded label is skipped and nothing is stored

```bash
agnes admin sharepoint labels items <cid> --label-id <label> --decision skip_label
```

```sql
SELECT item_id, outcome, decision, purged_at, reads
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND label_ids ? '<label>';

SELECT count(*) AS stored_but_should_not_be
FROM sharepoint_label_observations o
JOIN corpus_file_sources s ON s.source_stable_id = 'graph:' || o.item_id
WHERE o.connection_id = '<cid>' AND o.decision IN ('skip_label', 'skip_unreadable');
```

Pass: every row has `decision = skip_label` (a row whose last read failed shows
`skip_unread` and is retried by the next run), and the second query returns 0.
In the crawl report: `label_skips` equals the number of skip decisions read in
this run and no `/content` request was made for them.

### 2. A stored file that gains an excluded label is purged

Take a stored file, apply the excluded label to it in SharePoint (this changes
the file, so its cTag normally moves and the next crawl re-offers it), run the
crawl.

```sql
SELECT item_id, decision, purged_at, label_changed_at, prev_label_ids, label_ids
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND item_id = '<item-id>';
```

Pass: `decision = skip_label`, `purged_at` set, and the same
`corpus_file_sources` query as criterion 1 returns no row for the item. If the
label change did not move the cTag the crawl never re-offered the file: run
`--force-reprocess` and record this in criterion 6.

### 3. A file that loses the label is crawled again

Remove the label in SharePoint, run the crawl (with `--force-reprocess` if the
cTag did not move).

```sql
SELECT item_id, outcome, decision, label_ids, prev_label_ids, reads
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND item_id = '<item-id>';
```

Pass: `outcome = no_label`, `decision = keep`, `prev_label_ids` holds the old
label, and the item is present in `corpus_file_sources` again.

### 4. Per-label skip counts

```bash
agnes admin sharepoint labels summary <cid>
```

```sql
SELECT label, count(*) AS files,
       count(*) FILTER (WHERE decision IN ('skip_label', 'skip_unreadable')) AS skipped,
       count(*) FILTER (WHERE decision = 'audit_only') AS would_skip
FROM sharepoint_label_observations,
     LATERAL jsonb_array_elements_text(label_ids) AS label
WHERE connection_id = '<cid>' AND outcome = 'labelled'
GROUP BY label ORDER BY files DESC;
```

Pass: the `labels:` line of the summary equals this query.

### 5. Unreadable files are handled explicitly

```bash
agnes admin sharepoint labels summary <cid>
agnes admin sharepoint labels items <cid> --outcome unreadable_encrypted --limit 500   # --cursor <next_cursor> for the next page
```

```sql
SELECT ext, outcome, decision, count(*)
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND outcome IN ('unreadable_encrypted', 'unsupported_type')
GROUP BY ext, outcome, decision ORDER BY count(*) DESC;
```

Pass: with `on_unreadable: keep` every `unreadable_encrypted` row has
`decision = keep` (or `audit_only` under audit with `skip`), with
`on_unreadable: skip` and enforce every one has `decision = skip_unreadable` and
`purged_at` set when it had been stored. `unsupported_type` (`not labelable`) is always `keep`
(such a file cannot carry a label).

### 6. Does a label change move the cTag

```bash
agnes admin sharepoint labels summary <cid>
agnes admin sharepoint labels items <cid> --changed
```

```sql
SELECT item_id, prev_label_ids, label_ids, prev_ctag, ctag, prev_ctag IS DISTINCT FROM ctag AS ctag_moved
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND label_changed_at IS NOT NULL
ORDER BY label_changed_at DESC;
```

The summary line `label changed on N file(s): cTag moved on A, unchanged on B`
is the answer. A row only exists when the same file was read twice with a
different label, so apply, then remove, a label on a test file and re-read it
with `--force-reprocess` after each change. Decision rule: if B is 0 over the
sample, a normal crawl notices label changes by itself; if B is above 0, a label
added to an unchanged stored file is only caught by `force_reprocess` or a resync
and the follow-up is a periodic label recheck.

## What a pass looks like

- Criteria 1 to 5 hold on the pilot connection, criterion 6 has an answer.
- `by_outcome` in the summary has `error` and `throttled` below 1% of reads.
- In audit, the crawl report shows `label_reads` at or below `max_reads_per_run`;
  in every mode `errors` is unchanged against the previous run and `label_skips`
  equals the observations with a skip decision read in that run.
- Crawl duration grew by about reads x 0.43 s divided by crawl concurrency.

## Abort criteria

Set `mode: off` (live, no restart) and open an issue when any of these happens:

- `throttled` or `error` above 5% of reads, or `http_429` in the crawl report
  rising against the previous run (under `enforce` each is a file held back).
- A file carrying an excluded label is stored after an enforce run (criterion 1
  second query above 0).
- A file with no excluded label was purged (`decision IN ('skip_label',
  'skip_unreadable')` and `label_ids` holds no excluded id and `outcome` is not
  `unreadable_encrypted`).
- Crawl duration more than doubles with fewer than 20% of files reaching the
  hook.

## Checks in Datadog and SQL

Logs (the process that runs the extraction lane, the `extraction-worker` service in the
compose topology):

- `sharepoint label read failed: <ExceptionName>`: a reading raised; under
  `enforce` the file is held back and retried, under `audit` it is crawled. A
  steady stream means the connection's token or Graph is unhealthy.
- `sharepoint label purge failed: <ExceptionName>`: removing a stored copy
  failed; the file is not stored again and the next run retries the purge.
- `sharepoint label observation not recorded: <ExceptionName>`: the read worked
  but the row was not written (database trouble); skips still happened.

Run reports (the crawl's `extraction_runs.report`):

```sql
SELECT id, started_at, status,
       report ->> 'label_reads' AS label_reads,
       report ->> 'label_skips' AS label_skips,
       report ->> 'http_429' AS http_429,
       report ->> 'errors' AS errors
FROM extraction_runs
WHERE connection_id = '<cid>'
ORDER BY started_at DESC LIMIT 10;
```

Files an enforce run could not read and held back (remedy: fix the cause; the
next run retries them, and `agnes admin sharepoint extract <cid> --retry-failed`
retries the ones given up):

```sql
SELECT outcome, error_code, http_status, count(*)
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND decision = 'skip_unread'
GROUP BY outcome, error_code, http_status ORDER BY count(*) DESC;
```

In `audit`, the same reads are recorded as `keep`; list them with
`decision = 'keep' AND outcome IN ('throttled', 'error', 'forbidden', 'not_found')`.

Latency and volume of the label reads themselves:

```sql
SELECT date_trunc('hour', last_seen_at) AS hour, count(*) AS reads,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
FROM sharepoint_label_observations
WHERE connection_id = '<cid>' AND latency_ms IS NOT NULL
GROUP BY 1 ORDER BY 1 DESC;
```

Audit trail: `sharepoint_connection.labels_read` (summary and items reads) and
`sharepoint_connection.label_probe` (probes) appear in `audit_log` with the admin
as actor.
