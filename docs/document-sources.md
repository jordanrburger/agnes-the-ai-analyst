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
- Access: a document is readable by whoever may read the collection. Per-document permissions
  exist only for SharePoint (`src/sharepoint_access`).
- Creating the collection and connecting it to the source.

## Limits that stay open

- A new source fills the Collection's search index. The knowledge graph reads collection files only through a
  SharePoint connection (`run_facts_extraction`) and is not a goal for these documents.
- Chunking is 3200 characters with 400 overlap, with no awareness of headings or table rows, and
  the embedded text carries no title (TEAG-2397).
- SharePoint still uses its own writer (`connectors/sharepoint/crawler.py::_Ingestor`); moving it
  onto this contract is the rest of TEAG-2400.
- The document write lock fences a collection by its SharePoint routing. A document source passes
  `fenced=False` and the sink checks only that the collection exists and is not deleted.

## Using a LangChain document loader

`src/ingest/langchain_source.py::LangChainSource` turns any object with `lazy_load()` (every LangChain
`BaseLoader`) into a `DocumentSource`. It imports nothing from LangChain; the loader package brings its own.

```python
source = LangChainSource(loader, collection_id, prefix="wiki")
result = sync_documents(source, collection_id)
```

- The loader's `metadata["source"]` (change it with `id_key`) is the document id: `stable_id` is `<prefix>:<source>` (the prefix is not empty and has no `:`),
  `path` is `<prefix>/<source without its scheme>`, so two prefixes never share a path, and an `http(s)` source becomes `source_url`. A source of the form
  `scheme://...` (http, https, s3, ftp, file) is cut to scheme, host and path first: user info, query and fragment
  (signed-URL tokens) never reach the id, the path, the filename or the logs. Two sources that differ only by query
  then collide, so a loader whose ids live in the query needs an `id_key` that points at a stable field. A loaded
  document without
  that key raises `MissingDocumentId`.
- Consecutive loaded documents with the same id (the pages of one PDF) become one document. The same id coming back
  after another one raises `DuplicateDocumentId`. Pages of one document must be consecutive.
- A loader has no change feed, so every run reads everything and `sync_documents` skips what has the same content hash.
  Cost is one full read of the source per run. The whole listing is read first and its text is spooled to a temporary
  directory (the size of the listing, removed with the source object), so a duplicate id or a refused deletion is found
  before anything is written.
- A document stored under the prefix that the loader no longer returns is deleted. An empty listing deletes nothing unless `trust_empty_listing` is set, and a source never deletes documents of another prefix.
- Delete guard: when at least `guard_floor` (default 10) documents are stored under the prefix and more than
  `max_delete_share` (default 0.5) of them, counted before this run's adds, are missing from the listing, `changes()` raises `UnsafeDeletion` before any add
  or delete, so a truncated listing cannot empty a Collection. `allow_mass_delete=True` bypasses it. Below
  the floor a delete always goes through. A loader that fails raises, so nothing is deleted either.
- `title_key` names the metadata field that becomes the file name (`<title>.md`; `/`, `\` and control characters are
  replaced, 120 characters at most); `path` and `stable_id` stay id-based, so two documents with the same title never
  collide. `modified_key` names a metadata field with an ISO 8601 time (a trailing `Z` is fine, a missing zone is read
  as UTC, anything unparseable is ignored); it becomes `modified_at`, so an older revision never replaces a newer one.
- Access is the collection's. A loader gives no per-document permissions.
- Scheduling, credentials and creating the collection stay with the caller, as for every source.

## Google Drive

`connectors/google_drive/` connects one Drive folder to a Collection through a source connection of type `google_drive`.

- Config: `folder_id`, `collection_id`, optional `recursive` (default false), `schedule` (default `every 6h`, at least
  15 minutes apart, or `manual`) and `folder_name` (display only). The service account's JSON key is the connection's
  vault secret, read on every run and never written to disk; only a key whose `token_uri` is
  `https://oauth2.googleapis.com/token` is accepted.
- `DriveFolderLoader` checks that the folder is readable (a not-shared folder fails with 404 instead of listing as
  empty), lists it through the Drive v3 API following `nextPageToken`, keeps Google Docs only and exports each one as
  text with `files.export`. `source`, `title` and `when` come from the listing. A listing Google marks
  `incompleteSearch` raises `DriveListingIncomplete` and stops the run before any write. A Doc whose export fails
  arrives empty, keeps its stored text (it is skipped as `EmptyDocument`) and is named in `config.sync.last_error`.
  The needed packages (`google-api-python-client`, `google-auth`) are part of the server extra.
- A listing that is empty because the folder holds no Google Docs is trusted (`trust_empty_listing`), so removing the
  last Doc removes its copy, subject to the delete guard.
- `connectors/google_drive/sync.py::run_due` is the `document-source-sync` job, every 5 minutes. It syncs the connections
  that are due (`config.sync.last_run_at` against `config.schedule`), oldest run first, at most 10 per sweep, and no new connection starts after 20 minutes (one very large folder can run longer).
  Each connection uses the prefix `gdrive-<connection id>`, so two connections on one Collection never delete each other's
  documents. A payload `connection_id` syncs that connection now; `force: true` bypasses the delete guard.
- The server writes `config.sync` (`last_run_at`, `last_job_id`, `last_result`, `last_error`); an update of the connection
  keeps it. Deleting a connection, or changing its Collection, leaves the documents already synced where they are; remove them from the old Collection by hand. A Collection with a Google Drive connection is
  managed like a SharePoint one: hand uploads into it are refused.

## Testing a source

`tests/db_pg/test_document_source_sync_pg.py` drives the runner with an in-memory source. A new
source tests its own listing, paging and conversion, and can reuse that file's fake source to prove
the contract end to end.
