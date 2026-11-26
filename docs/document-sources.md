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

- The knowledge graph is built from collection files only through a SharePoint connection
  (`run_facts_extraction`), so a new source fills search but not the graph until TEAG-2045.
- Chunking is 3200 characters with 400 overlap, with no awareness of headings or table rows, and
  the embedded text carries no title (TEAG-2397).
- SharePoint writes through `CollectionSink` but keeps its own listing, retry queue and zone routing
  in `connectors/sharepoint/crawler.py`; it is not a `DocumentSource`.
- The document write lock fences a collection by its SharePoint routing. A document source keeps
  the default `fenced=False` and the sink checks only that the collection exists and is not deleted.
- Two sink options exist for SharePoint and a source should leave them alone: `origin` (the
  `sp_origin` written on every row, which the read side uses to tell SharePoint rows from hand
  uploads) and `connection_owned=True` (the write lock refuses a collection released from its
  connection, a document with no mapping yet that lands on a held path updates that row instead of being parked (a mapped document moving onto a held path still meets the unique path constraint), and
  only a `rejected` document raises, and blank text is stored instead of refused).

## Testing a source

`tests/db_pg/test_document_source_sync_pg.py` drives the runner with an in-memory source. A new
source tests its own listing, paging and conversion, and can reuse that file's fake source to prove
the contract end to end.
