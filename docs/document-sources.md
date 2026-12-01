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
  enforce its source permissions (`src/sharepoint_access`). Managed SharePoint, Google Drive,
  Confluence Cloud and Domino pilots require a verified document inventory per reader and content revision.
- Creating the collection and connecting it to the source.

## Limits that stay open

- The knowledge graph is built from collection files through the existing SharePoint crawler
  (`run_facts_extraction`). The managed source pilot makes its documents available for search and
  cited calculations. The current Graph producer excludes managed Collections before loading
  documents, and Graph ingest refuses them until a consumer can enforce the same reader scope.
- The shared ontology builder samples ordinary Collections. Managed pilot Collections require
  per-reader access and stay outside the builder's document previews and proposals.
- Chunking is 3200 characters with 400 overlap, with no awareness of headings or table rows, and
  the embedded text carries no title (TEAG-2397).
- The existing SharePoint crawler uses its own writer (`connectors/sharepoint/crawler.py::_Ingestor`).
  The separate delegated SharePoint document source prepares and indexes through this contract.
- The document write lock fences a collection by its SharePoint routing. A document source keeps
  the default `fenced=False` and the sink checks only that the collection exists and is not deleted.
- Two sink options exist for SharePoint and a source should leave them alone: `origin` (the
  `sp_origin` written on every row, which the read side uses to tell SharePoint rows from hand
  uploads) and `connection_owned=True` (the write lock refuses a collection released from its
  connection, a document with no mapping yet that lands on a held path updates that row instead of being parked (a mapped document moving onto a held path still meets the unique path constraint), and
  only a `rejected` document raises, and blank text is stored instead of refused).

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

## Google Drive with a service account

`connectors/google_drive/` connects one Drive folder to a Collection through a source connection of type `google_drive`.
People read the synced files according to their Collection and file grants in Agnes.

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
- `src/ingest/scheduled_document_sync.py::run_due` is the `document-source-sync` job, every 5 minutes. It syncs the connections
  that are due (`config.sync.last_run_at` against `config.schedule`), oldest run first, at most 10 per sweep, and no new connection starts after 20 minutes (one very large folder can run longer).
  Each connection uses the prefix `gdrive-<connection id>`, so two connections on one Collection never delete each other's
  documents. A payload `connection_id` syncs that connection now; `force: true` bypasses the delete guard.
- The server writes `config.sync` (`last_run_at`, `last_job_id`, `last_result`, `last_error`); an update of the connection
  keeps it. Deleting a connection, or changing its Collection, leaves the documents already synced where they are; remove them from the old Collection by hand. A Collection with a Google Drive connection is
  managed like a SharePoint one: hand uploads into it are refused.

## Confluence Cloud with a service account

A `confluence_service` connection syncs current pages from one Confluence Cloud Space. It starts with a dedicated, empty, private Collection owned by the administrator who configures the connection. The Space is set by numeric ID. The Atlassian Cloud ID identifies the gateway tenant and the site URL supplies the original page links. Sync reads the account's scoped API token from the connection vault on every run.

Each page is identified by its Confluence page ID within the connection. The worker stores page version fingerprints after a successful sync and skips body downloads for indexed pages whose versions are unchanged. An unsuccessful replacement leaves the previous version searchable. A complete listing and a verified Space are required before the run can remove pages. Pages that fail to download or index prevent removals in that run. When a proposed mass removal needs confirmation, subsequent runs leave the same pages in the index until the change is confirmed or the listing changes. The service-account setup is available on PostgreSQL and supports page text. Collection grants in Agnes control access to the synced copy.

## Google Drive with reader access

Enable `google_drive_documents` in `document_sources.available_types`, then choose **Add source**
and select **Google Drive** in **Admin → Data Sources**. If **Connection method** appears, choose
**Use each reader’s Google account**. The connection has a dedicated destination
Collection. Each enrolled Google account verifies a complete inventory for its own access to the
configured folder. The normal worker uses `document-reader-refresh` to publish the verified document
revisions for that reader. If an inventory is incomplete or lists conflicting revisions or paths for
one file, that reader's refresh fails. A complete empty inventory withdraws access to the last file.

Folder searches use the stored source path. When a reader-scoped path exceeds 2,048 UTF-8 bytes,
Agnes keeps the leading folder levels that fit and bounds the file name if needed. The source link
still points to the document at its original location.

## Testing a source

`tests/db_pg/test_document_source_sync_pg.py` drives the runner with an in-memory source. A new
source tests its own listing, paging and conversion, and can reuse that file's fake source to prove
the contract end to end.


### Cited lists, totals and joins in the pilot

Use `agnes collections exhaustive-query COL sum --table invoices --key invoice_id
--field amount --unit USD` for complete tables across a reader's published
pilot scope. In original Markdown, a heading such as `## invoices` names a
pipe table whose columns include `invoice_id`, `amount` and `amount_unit`. A sum
deduplicates records by key. When the source carries integer revisions, pass
`--version-field` to select the highest one. `list` returns distinct field
values. `join` uses the field as a foreign key into `--join-table` on
`--join-key` and returns `--join-field`, citing both source rows.
Use `--also COL2` to include another published pilot Collection.

To restrict the left table to named subjects, use `--where-field` and repeat
`--where-value` for every exact value. Agnes resolves record revisions first,
then checks that every requested value has a current matching record. Blank
cells in the selection column match none of the requested values. A missing
match produces an incomplete result without partial values. REST and MCP take
the same `where_field` and `where_values` array of at most 32 values.

Directly downloaded XLSX files and attachments keep a separate evidence projection
of their original cells. A visible worksheet can provide one contiguous
table. Query names use the normalized sheet and header names, so `Invoice
Amount` is `invoice_amount`. Use `--unit-field currency` when `Currency`
holds the unit. Workbook evidence cites the original sheet, cell addresses,
and file digest. A workbook with formulas, a hidden area, merged cells,
ambiguous names or an unsupported layout cannot produce a complete result.
Native Google Sheets are searchable through the XLSX export. Exact answers
require a directly stored XLSX file whose source extent can be verified.

Direct UTF-8 CSV files provide one table named after the file stem, with
one complete record per source line. A directly downloaded HTML file can
provide one explicitly headed table of plain, rectangular cells. Agnes
checks the complete source structure. HTML with hidden content, attributes
or other content outside the table requires a different evidence format.
CSV and HTML use normalized names and cite the original row and source digest.

#### Reviewed Evidence Manifest

An administrator can approve reviewed records for lists, totals and joins from directly downloaded
UTF-8 Markdown and text Documents. The reviewer is responsible for including every row for each
attested table. The manifest stores source text positions. Agnes verifies those positions and cites
the original digest and every source line used in a result. Completeness depends on the reviewer's
coverage of the source.

For a Document containing `Total 12.50 pct` on line 2, the manifest might include
the following record. Replace the example document digest with the SHA-256 of the original bytes.

```json
{
  "version": 1,
  "connection_id": "pilot-drive",
  "collection_id": "pilot-documents",
  "tables": {"totals": {"columns": ["metric", "value", "unit"], "numeric": ["value"]}},
  "documents": {
    "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa": {"totals": [[[2, 0, 5], [2, 6, 11], [2, 12, 15]]]}
  }
}
```

- A span has a one-based line number and zero-based Unicode character offsets with an exclusive end.
  CRLF and CR line endings are normalized to LF for positions. A UTF-8 BOM counts as the first character.
- Each row lists one span per column. Declare decimal values in `numeric` and, if needed, list columns
  in `key` to expose the combined key as `record_id`.
- Include a table with `[]` to attest that the Document has no rows for that table. An omitted table or
  an unreviewed Document leaves coverage incomplete unless the Document has supported native table evidence.

1. Compute the digest of the reviewed file with `sha256sum <file>` or `shasum -a 256 <file>`.
   Stage those exact bytes at `${DATA_DIR}/document-evidence/<manifest-sha256>.json` on the shared
   data volume. Give write access to authorized operators only.
2. In **Instance settings → Data sources**, open the advanced setting **Reviewed evidence manifests**.
   Save the complete map of Connection IDs to approved digests. Approval only affects exact results.
   Each reader still needs access to the Collection and the source Documents.
3. In **Admin → Data Sources**, open the Connection and choose **Refresh access** for each reader in
   **Reader access**. The refresh publishes the approved records for that reader's current inventory.

Removing a Connection from the map or changing its digest withdraws the prior approval immediately.
Queries based on an older manifest remain incomplete until the next successful refresh. A changed
Document needs a review of its new revision. Answers a reader has already received remain in their
conversation.

To let chat find names for exact queries, add an optional `planning` block to the manifest before
approving its digest. Name each table and its query key. Publish only columns and descriptions
suitable for everyone who can read the Collection, including readers who cannot see every Document.
For example, the `totals` table above can publish this schema.

```json
{
  "planning": {
    "totals": {
      "title": "Reported metrics",
      "key": "metric",
      "columns": {"metric": "Metric name", "value": "Reported amount", "unit": "Unit of measure"}
    }
  }
}
```

Each named column must exist in the declared table. For a composite key, use `record_id` as the key
and include it among the published columns. Publish up to eight tables and 24 columns in total.
The JSON schema returned to chat must fit in 4 KiB. Titles and descriptions are limited to 80 and
160 characters respectively.
Agnes exposes those names and descriptions in Collection details. Keep descriptions free of values,
file names, and other private information. Opening the result checks the reader's current access
and available evidence. After changing the manifest, approve the new digest and refresh access.
Keep the previous manifest file. Before returning to a release that predates `planning`, restore
the digest of that file in the approval map. Refresh reader access using the restored manifest.

#### Approved Calculations

Use an optional `calculations` block to publish a named list, sum or join. Set the Collection scope,
tables, keys and exact source units here so chat can prepare a result from the name and selected subjects.

```json
{
  "calculations": {
    "metric_total": {
      "title": "Total for the selected metrics",
      "selection": "Metric names",
      "additional_collection_ids": ["col_other"],
      "total_unit": "percentage points",
      "query": {
        "operation": "sum", "table": "totals", "key": "metric", "field": "value",
        "unit": "pct", "unit_field": "unit", "where_field": "metric"
      }
    }
  }
}
```

Publish up to eight calculations in a manifest. The query uses the table and column names declared
in that manifest. Include a short `selection` label when the query has a `where_field`. The reader
supplies those values from their question. Omit both fields for an approved calculation over the
whole scope. Declare every additional Collection explicitly. The reader must be able to query the
full scope. A missing required selection, permission or source record leaves the result incomplete.
Reviewed tables from the approved Collections must agree on the fields and key semantics the
calculation uses. An incompatible definition leaves the result incomplete.
For an approved sum of rates, set `total_unit` to `"percentage points"` when the question calls for
that unit. The source rows still have to match the declared `query.unit` exactly. This option
accepts `percent`, `pct` and `%` as source units and keeps the numeric sum and citations intact.

The Collection detail publishes the names and an operation revision. The MCP tool `collections_list`
can discover available calculations for one operation, such as `sum` for a total. Opening the private result
resolves that exact revision against the current approval. If the definition is changed or withdrawn,
ask Agnes to prepare a fresh result. When rolling back, restore a manifest digest supported by the
target version before starting it, then refresh reader access.

If a refresh cannot verify the staged manifest or a reviewed span, it logs the failure and continues
publishing the verified reader inventory for search. Exact answers that depend on the unavailable
evidence remain incomplete.

Every visible document in the selected snapshot needs source coverage for
an exact result. PDF and Office renderings and converted page bodies remain
searchable. Their rendered tables alone cannot establish source coverage.
After an upgrade, refresh managed sources to build the new evidence before
running complete lists, totals or joins.

The MCP tool `collections_exhaustive_query` and
`POST /api/collections/{collection_id}/exhaustive-query` use the same reader
scope. POST a JSON object with a `query` object (operation, table, key,
field and the optional parameters above) and optional `additional_collection_ids`.
A complete response includes source file IDs, content revisions, line numbers,
quotes and links where the connector provides them. Missing coverage, unreviewed prose, inconsistent units, a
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

### Handoff to a reader-scoped Graph producer

Use the prepared file reference `(collection_id, file_id, prepared_sha256)`
within an authenticated reader's verified snapshot. The Graph `source_doc_id`
can match several reader projections of identical prepared text. The prepared
reference identifies the file that supplied the exact content. Source metadata
and workbook evidence carry citations when available.

Before sending prepared content to an extraction model, check the current
reader snapshot and file revision through `ReadScope`. Before publishing
derived facts, check that the reader still has that same file revision. A
future producer also needs to carry evidence access into every fact, alias,
relationship and citation it publishes. The general Collection producer
is tracked in [TEAG-2045](https://linear.app/keboola/issue/TEAG-2045).

An ordinary Collection producer must exclude managed Collections before
scheduling, counting or creating document anchors, and at file selection.
A Collection can be reserved for a managed source after an earlier check.
Graph ingest must still reject managed writes until the consumer can keep
the reader scope through publication and every derived read.


### Delegated SharePoint pilot

Enable `sharepoint_documents` in the instance's existing `document_sources.available_types`
setting. In **Admin → Data Sources**, choose **Add source** and select **SharePoint**.
If **Connection method** appears, choose **Use an existing SharePoint folder**. Select an
existing SharePoint connection and a confirmed folder scope, and choose a distinct destination Collection.
You can select an eligible folder from an existing connection while the ordinary SharePoint
crawler is disabled.
The existing connection keeps its own crawler, permissions and schedule. The pilot currently
offers scopes without anonymization, exclusions, active ACL zones, date cutoffs or an applicable
Purview sensitivity label filter. Its worker uses the existing SharePoint file-size and format limits.
Use a pilot folder that contains only supported documents within those limits. If any visible
item cannot be verified or prepared, refresh stops and the inventory stays unpublished.

Use the Microsoft 365 site hostname and the client ID of a confidential Entra application with
Microsoft Graph delegated `Files.Read` and `User.Read`. An administrator provisions each
reader's delegated refresh token with `offline_access` and enters it with the application's client
secret in **Reader access**. Select the team member's linked Entra identity and enter their Entra
object ID. The worker verifies the account and tenant with Microsoft Graph before reading the folder.
The reader needs access to the original SharePoint Collection and the destination Collection.
The source identity, folder policy and credential must still match at publication and as results are read.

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
indexed before the new checkpoint is committed. When preparation is interrupted,
the next run can reuse already indexed revisions after checking each against a
new delegated inventory and access to its content. An interrupted run neither
advances the provider cursor nor makes any part of the new inventory visible.
Domino and delegated SharePoint perform a new delegated read for each run. A scope change revokes the stored checkpoint and requires
new reader authorization. A schedule edit keeps the credential. Switching
from standard preparation to Docling reprocesses the documents. A saved
`docling-cuda` setting uses the same preparation recipe and ongoing CPU
companion as `docling-cpu`.

Managed Docling profiles refresh preparations cached before complete-page OCR.

The access lease is five minutes. A longer cadence or a slow refresh can
leave an interval in which the reader sees no current publication.
Selecting a more frequent schedule does not extend the access lease.

The Docling profile requires the isolated CPU companion described below.
The separate first-batch runner can use a CUDA-enabled binary and a GPU.
Both OCR runtimes use Docling.rs 2.86.14 and the pinned model bundle without
network access. The CPU bundle includes the pinned CPU binary.

### First PDF OCR batch

The offline runner can process selected raster pages in 64 PDFs in one
Docling invocation, up to 200 pages. Each batch may contain up to 200 MiB of
PDF originals and up to 200 MiB of individually extracted PDF pages. Put the
approved originals directly in an existing staging directory owned by the
runner UID with mode `0700`. Use lowercase `.pdf` extensions and basenames
that start with an ASCII letter or digit and contain only ASCII letters,
digits, periods, hyphens or underscores. Run the planner in the
approved isolated Linux image with writable access to this directory.

```bash
python -m src.ingest.docling_batch plan --input-directory /batch/input
```

The planner selects the same image-only pages as ongoing document
preparation, preserves each PDF's full selected page set, and includes only
one copy of each original SHA-256 and page set. It writes `manifest-0001.json`
and further numbered manifests as needed. The summary counts PDFs without
OCR pages, including text-only PDFs, and duplicate originals. Zero manifests
means there are no batches to run. A malformed or oversized PDF stops planning
before publication. Each original must fit with its full selected page set even
when raster images shared by several pages are copied into separate page PDFs.
Correct the input and retry in the same directory if there are no manifests.
Keep staged originals unchanged and use one planner per directory. Use a fresh
directory to replan after publication or a filesystem write failure.

The runner also accepts a hand-authored manifest with `version: 1` and
items containing `id`, `file` (the local PDF basename), `sha256` of the
original PDF and zero-based `pages`. The isolated OCR runner uses the
pinned Docling binary and model bundle and has no source credentials.

```bash
python -m src.ingest.docling_batch --device cuda --manifest /batch/input/manifest-0001.json --output /batch/output/result.json
```

The result is created only when all requested pages have completed. An
operator can install it at `$DATA_DIR/docling-offline/result.json` with an
atomic rename. The directory and file belong to the ingest runtime UID and
use modes `0700` and `0600`. The result expires 15 minutes after installation.
For a larger import, run as many bounded batches as needed with
`--output-directory /batch/output` in place of `--output`. The runner writes
one result per original SHA-256 and selected page set. Use an existing output
directory that is empty before the first batch. Install the resulting files by atomic rename
into the instance's private `$DATA_DIR/docling-offline/results` directory with
the same ownership and permissions. Copy each file without preserving its
old modification time. Results from different batches can coexist. Keep the
runner's filenames and publish each original and page set only once.
If the runner reports a write failure, retry the batch in a fresh output directory.
The `docling-cpu` profile uses this output only for the pinned version and an
exact match of original file digest and requested page set. It tries the keyed
result first, then the single `result.json` file. When both formats lack a valid,
fresh match, the profile uses CPU OCR. The connector still reads and verifies the
current source revision and publishes through the same reader or SharePoint path.
Retire the staged originals and result files when the import finishes or they expire.

### CUDA runtime for the first batch

The upstream CUDA CLI supplies a Linux AMD64 image with CUDA 13.0.3 and
cuDNN 9.14.0.64. Verify its attested index and use the exact AMD64 child
from the approved private mirror. Follow the [container image publishing
procedure](container-images.md#keeping-a-version-available-automatically).
[Docling.rs CUDA release](https://github.com/docling-project/docling.rs/pkgs/container/docling-rs-cuda)

```text
index  sha256:f6099ee264c807e8dbbe90e5c22019ae70c8a1418c21e44f5d60acb82951f298
amd64  sha256:7c612a345cc57a573e39077040c382f2b51628d53bb16495f1bb4a1a558f1e40
```

```bash
gh attestation verify 'oci://ghcr.io/docling-project/docling-rs-cuda@sha256:f6099ee264c807e8dbbe90e5c22019ae70c8a1418c21e44f5d60acb82951f298' \
  --repo docling-project/docling.rs --format json
```

Build the runner from the exact Agnes commit. Set `DOCLING_CUDA_REPOSITORY`
to the private mirror repository without a tag or digest and
`AGNES_CUDA_RUNNER_TAG` to the approved private destination tag. The
Dockerfile pins the base digest, installs Python wheels using hashes from
`uv.lock`, and checks that the CUDA CLI and PDFium start without networking.

```bash
revision="$(git rev-parse HEAD)"
git archive "$revision" Dockerfile.docling-cuda uv.lock src | \
  docker buildx build --platform linux/amd64 --file Dockerfile.docling-cuda \
    --build-arg "DOCLING_CUDA_REPOSITORY=${DOCLING_CUDA_REPOSITORY}" \
    --label "org.opencontainers.image.revision=${revision}" \
    --tag "${AGNES_CUDA_RUNNER_TAG}" --push -
```

Record the published manifest digest and pull it to the GPU host as
`AGNES_CUDA_RUNNER_DIGEST` (`repository@sha256:…`). Supply the verified
Agnes model bundle on the host. The GPU driver must support CUDA 13.
[CUDA runtime requirements](https://github.com/docling-project/docling.rs/blob/v2.86.14/docs/MODELS.md#gpu-execution-providers-optional-off-by-default)

Use the approved private runner digest. The input and output directories
belong to UID 999 and have mode `0700`. Prepare manifests with only the
input directory mounted, without a GPU or model bundle.

```bash
docker run --rm --pull never \
  --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 999:999 \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=512m \
  --mount "type=bind,src=${DOC_SOURCE_GPU_INPUT},dst=/batch/input" \
  "${AGNES_CUDA_RUNNER_DIGEST}" plan --input-directory /batch/input
```

For recognition, record the SHA-256 of each planned manifest and use a single
assigned GPU. Mount the inputs read-only and give the runner a separate
output directory and the read-only model bundle. Run every numbered manifest.
With zero manifests, the loop finishes without starting the runner.

```bash
(
  set -e
  for manifest in "${DOC_SOURCE_GPU_INPUT}"/manifest-*.json; do
    test -f "${manifest}" || continue
    docker run --rm --pull never --gpus "device=${DOC_SOURCE_GPU}" \
      --network none --read-only --cap-drop ALL \
      --security-opt no-new-privileges --user 999:999 \
      --tmpfs /tmp:rw,noexec,nosuid,nodev,size=512m \
      --mount "type=bind,src=${DOC_SOURCE_GPU_INPUT},dst=/batch/input,readonly" \
      --mount "type=bind,src=${DOC_SOURCE_GPU_OUTPUT},dst=/batch/output" \
      --mount "type=bind,src=${DOCLING_BUNDLE}/models,dst=/opt/agnes/docling/models,readonly" \
      "${AGNES_CUDA_RUNNER_DIGEST}" --device cuda \
      --manifest "/batch/input/${manifest##*/}" --output-directory /batch/output
  done
)
```

Run a one-page synthetic batch before admitting pilot files. For the CPU
check on the same image, omit `--gpus`, set `NVIDIA_VISIBLE_DEVICES=void`
and use `--device cpu`. Use a separate empty output directory for each device. Compare the
same PDFs, page selections and model bundle on CPU and CUDA. Record
wall time including transfer, peak device memory, any changed evidence
and whether every manifest page was produced. Plan GPU time with the
operator. The ONNX Runtime arena limit applies to each session separately.

### Ongoing CPU OCR in an instance

An instance can give the worker an isolated CPU companion for PDFs that
miss the staged batch. Start `python -m src.ingest.docling_cpu_worker
--directory /ocr-share --runtime /opt/agnes/docling` inside a separate Linux
container using the pinned image. Mount only the instance's private
`docling-offline` directory at `/ocr-share` and provide local scratch space.
Run as the same non-root UID as the ingest worker, without networking,
with all capabilities dropped and no new privileges. Do not mount service
credentials, the application data directory or the Docker socket.

The `docling-cpu` profile uses `cpu-ocr.sock` in that shared directory for
bounded requests. It reads up to 200 selected pages per PDF in requests of
at most 50 pages under one six-minute document deadline. Each request
transfers the same original PDF and its selected page numbers. A missing
or empty page result, an exceeded limit or an unavailable OCR runtime
prevents preparation from completing. For both staged and ongoing Docling OCR,
the assembled PDF text must fit within five million characters. If preparation
fails, a managed reader cannot publish a new inventory from that refresh. For a fleet pilot,
configure the companion only on the designated pilot instance. Provision
the approved native bundle read-only and use the matching private Agnes image
at an immutable digest. A SharePoint crawl also requires the extraction lane.

Once the host has the image and the bundle, the companion can run from the
same application build. Here `AGNES_IMAGE_DIGEST` names the private application
image by digest, `DOC_SOURCE_SHARE` is the instance's `docling-offline`
directory and `DOCLING_BUNDLE` contains `docling-rs` and `models/`.
The Fleet host-mount layout uses `/data/docling-offline`. Use mode `0700`
and the ingestion UID. On a Linux AMD64 host, check that `/proc/cpuinfo`
lists `avx2` before bringing up the companion.

Prepare the native CPU bundle on a build machine with internet access. Choose
the Linux architecture of the worker. Both commands validate the binary,
model files and license files against the repository's pinned hashes.

```bash
python3 scripts/ops/prepare_docling_bundle.py prepare --arch amd64 --output "${DOCLING_BUNDLE}"
python3 scripts/ops/prepare_docling_bundle.py verify --arch amd64 --bundle "${DOCLING_BUNDLE}"
```

Install the verified bundle in a root-owned directory outside `/data`, such as
`/opt/agnes-docling/2.86.14`. Keep the bundle and its parent directories
read-only for the ingestion UID. Fleet mounts `/data` writable in Agnes
services and assigns ownership of its application directories to that UID.

```bash
docker run -d --name agnes-docling-cpu --restart unless-stopped --pull never \
  --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user 999:999 \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=512m \
  --mount "type=bind,src=${DOC_SOURCE_SHARE},dst=/ocr-share" \
  --mount "type=bind,src=${DOCLING_BUNDLE},dst=/opt/agnes/docling,readonly" \
  --entrypoint python "${AGNES_IMAGE_DIGEST}" \
  -m src.ingest.docling_cpu_worker --directory /ocr-share
```

Docker restarts a running companion after an ordinary host reboot. Fleet
replacement preserves the data disk, including `/data/docling-offline`.
The private image, installed bundle and companion container must be
restored on the new VM.

Before planned replacement, save the affected Docling source schedules,
set them to `manual` and let their queued or active reader refreshes finish.
After replacement, pull the approved application image by digest, install
and verify the pinned native bundle and recreate the companion. Verify a
synthetic selected-page OCR request over the socket as the ingest UID.
The listener starts before the first request validates the runtime, so
use the returned page text to establish readiness. Run a manual reader
refresh and check its publication before restoring each saved schedule.

Test a representative complete reader refresh within the pilot time
limits. Delegated SharePoint allows 230 seconds for inventory, download,
preparation and revalidation. All managed sources have a five-minute
reader publication window. If CPU preparation cannot fit the window,
stage an OCR result for the exact PDF revision using the first-batch
procedure and rerun the refresh.

### Comparing with the graph reference

With the existing `features.ontology_query_map` setting enabled, semantic
search narrowed to managed pilot Collections embeds the question with any
matching ontology aliases the reader can access. The initial lexical lookup
and the final reranker use the original question. This works with semantic
model definitions before any facts are published to the graph. Exact
calculations still require verified source coverage.

Capture A, B, C and G over the same frozen corpus, questions, principals,
authorized source revisions and answer protocol. Before capturing the runs,
agree the candidate, tolerance and minimum gold accuracy for each question
category. Record these with the independent answer labels in the locked
cases JSON. Set `acceptance.candidate` to B or C and give every category a
`margin` and `minimum_accuracy` in `acceptance.categories`.

Run `python -m scripts.eval.search_pilot_parity --help` for the file contract.
The selected candidate must meet the minimum gold accuracy for each
language, category and operation group and for each reader in that group.
The paired confidence bound uses the full group. Refusals form their own
groups. Answers beyond the locked protocol deadline count as timeouts.
Supply measured answer time for the selected candidate and the reference
Graph run. Their returned answers need timing evidence for acceptance.

Older locks support diagnostic scoring with `--candidate` and `--margin`.
Formal acceptance requires locked thresholds. An observed unauthorized
reference blocks the gate. An exact answer without coverage also blocks
the gate when reported by the reference Graph run or the selected candidate.
Exact answers require complete record sets, exact sums or joined records
with evidence from both sides.

### Replacing a managed Collection

To change the destination of a bound source, delete the old Collection and
wait for its content purge before saving a new destination. The source then
needs new reader credentials for the new scope. Deleting a source revokes
its reader access immediately. An empty Collection can be reused, and a
Collection with indexed documents keeps its reservation until retirement.

### Retiring a pilot before an image rollback

Before upgrading, record the current image digest and PostgreSQL revision.
Verify that the database and the corresponding document storage can be restored
to the same recovery point. A roll-forward on the current schema can retain
pilot data. Returning to a schema before managed sources requires retiring them.

Withdraw the managed provider types on the lab instance before stopping the
reader schedules. Remove the affected reader credentials and retire only the
dedicated pilot Collections using the normal Collection delete operation. A
busy refresh causes a conflict and leaves the Collection in place. Wait for
the refresh to finish and retry the retirement. Wait for both Collection
purge jobs to succeed before proceeding. Stop every application process and
worker before running the database downgrade.

Confirm the retired Collection IDs have no remaining file, source or chunk
rows and no downloadable knowledge packages. Confirm that all delegated
SharePoint reader enrollments have been removed. The upstream source remains
the authority for a subsequent rebuild of those Collections.

A pre-pilot binary refuses to start against an unknown Alembic revision. The
[exact-target downgrade helper](migrations.md#migration-step-in-cicd) commits
each revision separately. Its dry run lists the revisions. Rehearse the real
downgrade on a disposable copy to exercise the guards before changing the
instance. For an image at `0656_fast_path_decisions` and a candidate at
`0704_sharepoint_reader_binding`, use the candidate's helper with
`--target-rev 0656_fast_path_decisions`. With managed content still present,
the downgrade can stop at `0702_document_reader_access` after removing workbook
evidence. Upgrading again creates an empty workbook evidence table. Restore
the matching backup if this happens and pilot data must be retained.

Confirm the exact target revision before starting the older image with schema
checks enabled. Verify instance health and read access to a preserved ordinary
Collection before reopening the instance.
