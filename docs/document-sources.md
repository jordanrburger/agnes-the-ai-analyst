# Document sources

A document source is a connector that hands over documents, not tables. A Confluence or wiki
connector, a file share and SharePoint are document sources. The embedding model is never called
by the connector: it hands over Markdown text and the shared ingest path chunks, embeds and indexes
it. Table connectors (BigQuery, Keboola, Jira) are a different contract (`extract.duckdb`,
[`architecture.md`](architecture.md#extractduckdb-contract)).

## What a source implements

`src/ingest/source_sync.py` defines the contract. A source has two methods:

```python
class DocumentSource(Protocol):
    def changes(self, cursor: str | None) -> Iterable[SourceChange]: ...
    def download(self, stable_id: str) -> IncomingDocument: ...
```

- `changes(cursor)` lists what happened since `cursor` (`None` is the full listing): one
  `SourceChange(stable_id, deleted, cursor)` per new, changed or deleted document. `cursor` is the
  source's own position after that change (a timestamp, a page token, a change id); the runner
  stores nothing itself.
- `download(stable_id)` returns one `IncomingDocument`, already converted to Markdown:

| Field | Meaning |
|---|---|
| `stable_id` | id that survives rename and move, for example `confluence:page:123456` |
| `path` | where the document sits in the source, for example `ENG/Architecture/Search design` |
| `filename` | the name shown to readers; `.md` is appended when it does not end in `.md` or `.markdown` |
| `markdown` | the text: headings as `#`, tables as pipe tables, pictures replaced by a disclosure marker (`[image 1 of 1 in this document — not indexed, page 1]`), source chrome removed. Empty text is refused |
| `source_url` | link back to the source; kept only when it passes the URL safety check |
| `modified_at` | last change in the source; an older revision never replaces a newer stored one |
| `image_count` | pictures in the document that are not indexed |
| `source_sha256` | hash of the source content; defaults to the hash of `markdown` |

`src/ingest/convert.py::convert_to_markdown` converts office files and HTML for attachments.

## What the runner does

```python
result = sync_documents(source, collection_id, cursor)
```

For every change it downloads the document and writes it into the collection through the same
path a wizard upload takes (`app.api.collections._upsert_corpus_file`), then chunks and embeds it
with `ingest_file`. A deleted document is purged like a hand delete (row, blobs, chunks, derived
rows, orphaned graph subjects).

- Idempotent: a document is matched by `(collection, stable_id)`, keeps its row id, and an unchanged
  indexed document is left alone, so a rerun is safe.
- A document counts as synced only when the index finishes it (`indexed`). A `rejected` or
  `needs_review` document, and one with no text, is a failure of that document.
- A revision older than the stored one is skipped before anything else, a blank one included, and it never clears an earlier failure of that document.
- A path belongs to one document. A hand upload on the same path is held like any other row; `CollectionSink(adopt_unmapped_paths=True)` lets a connector that owns the whole collection adopt such a row instead, which replaces its content and removes it when the source deletes the document. When another document holds the path a document now has, the
  document is stored under `<path>~<stable_id>` and reported as `PathTaken`, so no row is taken
  over and nothing is lost; the next run moves it to its real path once the holder has moved. Two
  documents that swap paths converge in two runs.
- A later change that succeeds for the same `stable_id` (a delete after an edit, a second edit)
  clears an earlier failure of that id.
- A failing document is reported in `result.failed` (`stable_id` to a short error) and does not
  stop the others. The error is the exception's class and its first 200 characters.
- `result.cursor` is the cursor of the last change when every change succeeded. When any failed it
  is the cursor you passed in, so the next run replays the whole window and retries the failures.
- Counts: `added`, `updated`, `unchanged` (an older revision counts here), `deleted`.

Requires the Postgres app-state backend: `corpus_file_sources` exists only there, so on a DuckDB
instance `sync_documents` stops when it builds its sink, before it reads a change.

## What the connector still owns

- Scheduling and storing the cursor (a worker job kind per source). `sync_documents` is a plain
  function: call it from the job and persist `result.cursor`.
- Credentials, paging, rate limits and the source's own change feed.
- Access: ordinary collection documents follow collection and file grants. SharePoint can also
  enforce its source permissions (`src/sharepoint_access`). Managed Google Drive, Confluence
  Cloud and Domino pilots require a verified document inventory per reader and content revision.
- Creating the collection and connecting it to the source.

## Limits that stay open

- The knowledge graph is built from collection files only through a SharePoint connection
  (`run_facts_extraction`), so a new source fills search but not the graph until TEAG-2045.
- The shared ontology builder samples ordinary Collections. Managed pilot Collections require
  per-reader access and stay outside the builder's document previews and proposals.
- Chunking is 3200 characters with 400 overlap, with no awareness of headings or table rows, and
  the embedded text carries no title (TEAG-2397).
- SharePoint still uses its own writer (`connectors/sharepoint/crawler.py::_Ingestor`); moving it
  onto this contract is the rest of TEAG-2400.
- The document write lock fences a collection by its SharePoint routing. A document source passes
  `fenced=False` and the sink checks only that the collection exists and is not deleted.

## Testing a source

`tests/db_pg/test_document_source_sync_pg.py` drives the runner with an in-memory source. A new
source tests its own listing, paging and conversion, and can reuse that file's fake source to prove
the contract end to end.


### Cited lists, totals and joins in the pilot

Use `agnes collections exhaustive-query COL sum --table invoices --key invoice_id
--field amount --unit USD` for complete tables across a reader's published
pilot scope. A Markdown heading such as `## invoices` names a pipe table
whose columns include `invoice_id`, `amount` and `amount_unit`. A sum
deduplicates records by key. When the source carries integer revisions, pass
`--version-field` to select the highest one. `list` returns distinct field
values. `join` uses the field as a foreign key into `--join-table` on
`--join-key` and returns `--join-field`, citing both source rows.
Use `--also COL2` to include another published pilot Collection.

The MCP tool `collections_exhaustive_query` and
`POST /api/collections/{collection_id}/exhaustive-query` use the same reader
scope. POST a JSON object with a `query` object (operation, table, key,
field and the optional parameters above) and optional `additional_collection_ids`.
A complete response includes source file IDs, content revisions, line numbers,
quotes and links where the connector provides them. Missing coverage, non-tabular prose, inconsistent units, a
conflicting record or a changed permission during calculation produce an
incomplete response without an amount or items. A single request covers up
to eight Collections and 256 visible documents. Use your own interactive
credentials in the web interface, CLI, or MCP client to read these sources.
For a private web conversation, call the MCP tool with `private_card=true`.
The card records the requested calculation. When its owner selects **Show
private result**, Agnes claims the conversation as private, checks the source
permissions, and calculates the answer for that browser. Only the calculation
request appears in the conversation history. The displayed answer clears after
30 seconds or when the reader leaves the window. Opening it again rechecks
the source permissions. Shared chats, delegates and general agent credentials
cannot read the protected document content.


### Recurring reader refresh

Set the connection's `schedule` explicitly to enable recurring refresh.
An empty schedule or `manual` leaves refresh under operator control. The
scheduler checks due readers once per minute on a Postgres instance with
an enabled document provider. It enqueues at most one active refresh per
connection and reader. A newly scheduled reader with no previous attempt
is due on the first check. An explicit `on_change` schedule asks the
worker to check the source on every tick. The worker suspends the old reader publication
while refreshing and publishes a new inventory only after verification.

Drive and Confluence retain the provider checkpoint and the indexed revision
of each prepared document after a successful publication. On the next run,
the worker still checks the delegated reader, inventory and the provider
revision before reusing an unchanged document. Changed files are prepared and
indexed before the new checkpoint is committed. Domino performs a new delegated
read for each run. A scope change revokes the stored checkpoint and requires
new reader authorization. A schedule edit keeps the credential. Switching
between Docling CPU and CUDA keeps the prepared recipe, while switching from
standard preparation to Docling reprocesses the documents.

The access lease is five minutes. A longer cadence or a slow refresh can
leave an interval in which the reader sees no current publication.
Selecting a more frequent schedule does not extend the access lease.

Docling profiles require the pinned native binary and models under
`/opt/agnes/docling` in the worker runtime. The CUDA profile also requires
GPU access and a CUDA-enabled binary. PDF OCR is executed without network
access. Check worker availability before selecting the profile.

### Retiring a pilot before an image rollback

Withdraw the managed provider types on the lab instance before stopping the
reader schedules. Remove the affected reader credentials and retire only the
dedicated pilot Collections using the normal Collection delete operation. A
busy refresh causes a conflict and leaves the Collection in place. Wait for
the refresh to finish and retry the retirement. Wait for both Collection
purge jobs to succeed before proceeding.

Confirm the retired Collection IDs have no remaining file, source or chunk
rows and no downloadable knowledge packages. Deleting the configuration or
expiring the access lease on its own is insufficient because an older image
does not recognize document-reader leases. The upstream source remains the
authority for a subsequent rebuild of those Collections.

A pre-pilot binary expects its own Alembic revision. Rehearse the rollback on
a disposable copy first. For an image at revision `0654_issue_comment_automated`
and a candidate at `0655_document_reader_access`, use the candidate's migrator
to downgrade the retired copy to `0654_issue_comment_automated`, then start the
older image. Check health and access to a preserved legacy Collection before
using the same procedure in the fleet environment.
