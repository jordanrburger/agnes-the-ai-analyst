---
title: "Making files available: what to index and who can read it"
summary: Best practices for bringing files and SharePoint documents into collections, what indexing does with them, what to leave out, and how to decide who can read them.
section: Working with data
order: 12
---

This page explains where files belong, which files are worth indexing and
how to decide who can read them. An admin can connect SharePoint by following
[the SharePoint admin guide](/documentation/admin-sharepoint).

## How files get into {{ brand }}

- **Upload them yourself.** Add files to a collection in the
  [Library](/library), or attach a file to a chat. The copy in {{ brand }}
  stays as it was on the day of the upload.
- **Connect SharePoint.** An admin connects SharePoint folders, and
  {{ brand }} reads them again on the crawl schedule the admin sets, so
  changes in SharePoint arrive without anyone uploading them. Optionally,
  the admin can also make {{ brand }} follow the SharePoint permissions:
  each person then sees only the documents they can open in SharePoint.
- **Connect a pilot document source.** On [Data sources](/admin/data-sources), an
  admin can choose **Add source** and select **SharePoint**, **Google Drive**,
  **Confluence Cloud** or **Domino**, as available on the instance. For SharePoint
  and Google Drive, the pilot requires the instance to enable the reader access
  option for that source. When both methods are available, choose **Use an
  existing SharePoint folder**, **Use each reader’s Google account** or **Use each
  reader’s Atlassian account** under **Connection method**. When reader access is the only method, continuing opens
  **Scope and destination** directly. An instance that offers only the tenant
  connection or service account opens that method’s setup.
  A pilot reader needs access to both the collection and the source documents.
  The source reader's documents appear after a successful verification and
  disappear when verification expires or is withdrawn. The admin can see
  configured readers and their current verification status under **Reader access**.
  Select a reader to refresh or remove their access, or use **Team member**
  to add someone. A refresh schedule also checks the configured readers automatically.
  During verification, that reader's previous inventory is withheld until the new check succeeds.
  To open documents from the SharePoint pilot, the reader also needs access to the original
  SharePoint collection and a linked Microsoft Entra account.

With the [Confluence Cloud service account method](/documentation/admin-confluence),
a Collection’s permissions govern access to the synced pages.

For Confluence Cloud with reader access, fill in **Attachment download hosts** if downloads redirect to
another host. Enter exact HTTPS hostnames separated by commas or spaces, such as `media.example.com`,
without schemes, paths, ports or wildcards. Confluence credentials stay with the original site.
Use **Edit hosts** in the source settings to change the list, or clear the field and save to
remove it. Saving the change resets access for existing readers. Under **Reader access**,
re-enter each reader's credential and verify their access to make their documents visible again.

## Best practices in short

- **Decide who reads what before you upload.** People with access to an
  ordinary collection can read its uploaded files unless file access is
  restricted. Connected sources may also require source permissions. If
  two groups need separate sets of uploads, use separate collections.
- **Grants only add up.** There is no "everyone except" rule. To keep a
  file from one group, put it in a collection that group does not get.
- **Index what people ask about.** Good candidates are policies, handbooks,
  contracts, specifications, project documents, meeting notes and decks.
  Leave out drafts, old versions, duplicates and exports of reports that a
  system already keeps.
- **Start small.** Begin with one folder or a few files, ask {{ brand }} the
  questions people will ask, check the answers and the cited documents, and
  only then add more.
- **Prefer a connected source to uploads for documents that change.** An
  uploaded file stays as it was on the day of the upload. A connected
  SharePoint folder is read again on the crawl schedule the admin sets.
- **Do not treat masking as access control.** Anonymizing a SharePoint folder
  hides e-mail addresses, links and names for everyone equally. It does not
  decide who can read the folder. Uploaded files are never anonymized; only a SharePoint
  scope can be.

## Where a file belongs

| You have | Put it in | Why |
|---|---|---|
| Documents people will ask questions about (PDF, Word, PowerPoint, text, web pages, e-mails) | A **collection** in the [Library](/library): upload it, or ask an admin to connect the SharePoint folder | {{ brand }} indexes the text, searches it when someone asks and cites the document |
| A spreadsheet, CSV or JSON file with data | Upload it to a collection too; it becomes a **table** | You get answers by querying it, not by text search. See [Spreadsheets and CSV files as tables](/documentation/finding-data#spreadsheets-and-csv-files-as-tables) |
| Data that a system already keeps (a CRM, a data warehouse, Keboola) | A **data package**: an admin registers the tables | An exported file is right on the day you export it and wrong a month later, and {{ brand }} cites it with the same confidence either way |
| A file for one question in one chat | **Attach it to the chat** | It is for that conversation; see [Files in a chat](#files-in-a-chat) |
| A rule, a definition or a fact the whole organization should know | **Company memory** | See [Company memory](/documentation/corporate-memory) |

To decide between a collection and a data package, ask: *when this changes,
who updates it in {{ brand }}?* If a person does, use a collection. If a
system already knows the new value, register the system as a source. Often
both are right: the table holds the numbers, and a document in a collection
says what they mean.

## What indexing does

When a document arrives in a collection, {{ brand }} processes it in the
background:

1. **Reads the text.** It converts the file to text: PDF, Word, PowerPoint,
   HTML, e-mail and the other supported types. Images are read by an AI
   model (**Transcribe images with AI** in Instance settings, on by default;
   when an admin turns it off, images wait unread). Each image is a paid AI
   call; see [What indexing costs](#what-indexing-costs).
2. **Splits the text into chunks** and makes them searchable, both by words
   and by meaning. The search by meaning runs on the {{ brand }} server and
   sends no text to an AI provider.
3. **Answers from it at question time.** When someone asks, the agent
   searches the collections that person can read and cites the documents it
   used. Indexing does not train or change the AI model. A document that
   leaves the collection is no longer found.

Two more things can happen on top of this:

- **Facts for the knowledge graph** (an admin turns it on). {{ brand }} can
  read SharePoint documents with an AI model and record the people, companies, projects and
  other entities they mention, with links between them. This is off by
  default because it costs AI tokens for every document.
- **Copies on computers** (automatic). When someone works with
  {{ brand }} through an AI agent on their own computer, the agent keeps a
  search copy of the collections that person can read. Very large
  collections are left out. When the person's access ends, the copy is
  removed the next time their agent syncs with {{ brand }}; until then it
  stays on their computer.

A document's status in its collection tells you where it is: **Pending**,
**Processing**, **Indexed**, **Needs review** (no usable text came out of
the file) or **Rejected** (for example, the file type is not supported, or a
PDF has no text). See
[Files and the knowledge graph](/documentation/finding-data#files-and-the-knowledge-graph)
for what you see on a file's page.

### Which files work

These are the rules for files you upload. SharePoint documents follow the
crawl's own rules; see
[Choose what to connect](/documentation/admin-sharepoint#choose-what-to-connect).

- **Documents:** PDF, Word (`.docx`), PowerPoint (`.pptx`), Visio (`.vsdx`),
  EPUB, HTML, RTF, Markdown, plain text and e-mail (`.eml`; attachments
  inside an e-mail are skipped).
- **Data:** CSV, TSV, Excel (`.xlsx`, `.xlsm`), JSON, JSONL and Parquet
  become tables.
- **Images:** PNG, JPEG, GIF and WebP.
- **Archives:** a ZIP file is unpacked, and each supported file inside it
  becomes its own document (up to 1,000 files and 1 GB unpacked).
- **Not accepted:** old Office formats (`.doc`, `.xls`) and Outlook `.msg`.
  Save them as `.docx`, `.xlsx` or `.eml` first.
- **Size:** up to 100 MB per uploaded file, 20 MB for a file attached in a
  chat.
- **Scanned PDFs:** an uploaded PDF that contains only page images has no
  text to search. Scan OCR is on by default when the instance has an AI model
  credential: the model reads the pages and
  the file is indexed; if reading fails, the file shows **Needs review** with
  the reason. When an admin has turned scan OCR off, the file is rejected: run
  it through OCR first (most scanners and PDF tools can add a text layer).

### Prepare scanned PDFs

For a connected pilot source, **Docling on CPU** reads scanned PDF pages
with the instance's isolated OCR worker. Pages with usable text keep their
regular extraction. Ask the instance operator to provision the OCR worker
before selecting this profile. A scan that needs OCR fails preparation when
the worker is unavailable and there is no matching preprocessed result.
Changing the preparation profile causes the next sync to revisit the scope.
Later syncs prepare new or changed files. The operator can use a separate
GPU batch for the initial import and stage its results for verification
by the connector.

## What indexing costs

Reading the text of a document, splitting it and searching it run on the
{{ brand }} server and cost no AI tokens. These steps call an AI model, and
the AI provider bills every call:

| Step | Runs | What makes it cost more | Row in **LLM cost** |
|---|---|---|---|
| Transcribe images with AI | On by default | One call per image file, roughly a cent each at the default model: uploaded, attached in a chat, inside a ZIP file or from SharePoint. Pictures inside Word or PowerPoint files are not sent | `vision` |
| Scan OCR | A PDF without a text layer, for uploads and for SharePoint, unless an admin turned it off; also an Office file that had to be converted to PDF and has no readable text | One call per page of a scanned PDF, roughly a tenth of a cent per page, up to 50 pages by default, and usually one short check of the first pages that can stop a document not worth reading | `ocr` |
| Facts for the knowledge graph | When an admin turns it on | Every document read; a re-read shows its estimated cost first, see [what limits it](/documentation/admin-sharepoint#what-fact-extraction-reads-and-what-limits-it) | `extraction` |
| Name detection by an AI model | When the server operator switches Anonymize to it | Every document in an anonymized folder, about $5 per 1,000 documents at the default model | `anonymization` |

**Where an admin sees the cost.** Open [Telemetry](/admin/telemetry) and
find the **LLM cost** section. It shows the AI cost for each feature that
used AI (the **Workload** column) for the last 24 hours, 7 days, 30 days or
all time. Image transcription is the row named `vision`, separate from
`chat`. An image attached in a chat shows up in both: the chat reads it
(`chat`), and its copy in the Library is transcribed (`vision`). From the
command line, `agnes admin telemetry llm-cost` shows the same numbers. The
cost view needs an instance whose app state is on Postgres; on other
instances the section says so and shows no totals.

**Nothing caps image transcription.** No budget or spend limit stops it, so
a ZIP file with hundreds of images, or a SharePoint folder full of photos
and scans, is read image by image. Of the steps above, only facts
extraction can have a daily spend cap, and only after an admin turns it on
and sets an amount
([Daily spend cap](/documentation/admin-sharepoint#what-fact-extraction-reads-and-what-limits-it)).
Before you add many images, add a few, then check the `vision` row.

**When image transcription is off,** new images stay **Pending** and search
cannot find them. Turning it back on does not process them by itself, and
the collection page has no button for a pending image. Someone with Editor
access processes each one again: ask {{ brand }} to re-ingest it, or run
`agnes collections reingest <collection id> <file id>`.

## What to index and what to leave out

Index a document when people will ask questions it answers and when it is
the version they should rely on. Leave it out when:

- **It is a draft, an old version or a copy.** The agent cannot tell which
  of two similar documents is the valid one, and it cites both with the same
  confidence. Keep one current version.
- **It is an export of data a system keeps.** Register the source instead
  (see [Where a file belongs](#where-a-file-belongs)).
- **Some of the people who can read the collection must not see it.** Put
  it in another collection, or keep it out of {{ brand }}.
- **It has no readable text,** such as scans without OCR, videos, audio,
  program files or fonts. The SharePoint crawl skips media and program files
  on its own.
- **Nobody will ask about it.** Large dumps of logs or raw records make
  search slower and answers noisier.

For SharePoint, the same rules decide which folders an admin connects. Pick
the folders that hold finished, shared documents (policies, a project
library, a knowledge base), not a whole site with everyone's working files.

## Who can read a file

How a file came in decides who controls access to it:

| Way | Who decides who reads a file | Good for |
|---|---|---|
| Upload the files yourself | You, by sharing the collection | A few files, or files from anywhere |
| Connect a SharePoint folder, read model *Collection* | An admin, by sharing the collection. SharePoint permissions are not used | Folders that every reader may read in full, such as policies or a handbook |
| Connect a SharePoint folder, read model *Document* | SharePoint: people see the documents they can open there. The collection is shared with *Everyone* | Folders whose documents have different audiences |

The read model is one setting for the whole instance, chosen by an admin. The
*Document* model needs every reader to sign in with Microsoft. See
[Which read model to choose](/documentation/admin-sharepoint#which-read-model-to-choose).

A collection name needs at least one visible character. You can rename an
existing collection whose name looks blank or edit its other details.

**A collection you create is private to you** until you share it (an
instance can be set to share collections that admins create with *Everyone*
from the start). You, the
admins and anyone you share it with can read it.

**Share a collection** with its **Share** dialog in the [Library](/library).
You can share with groups you are a member of and with *Everyone* (every
account, including people who join later). To share with another team, ask
an admin. Each group gets one of two levels:

- **Reader** can find, open, search and download the documents.
- **Editor** can also upload, replace, move and delete them. *Everyone* can
  only be a Reader.

See [Who can change a shared collection](/documentation/finding-data#who-can-change-a-shared-collection)
for the details.

A spreadsheet or CSV that becomes a SQL table keeps its table name when you
move the file to another collection, and the table follows it: people who can
open the collection the file left lose the table, and people who can open the
collection it joined get it.

**Share one document** from its own page when one more group needs access.
Its owner or an admin can share it with groups or *Everyone*. Recipients
can find the document in the Library and in search, then open or download
it. The rest of the collection still requires a collection grant. If you
share many individual documents, consider splitting the collection.

**Agents** read at most what their owner can read, and an admin's agent does
not get the admin's access to everything. When someone else uses a shared
agent, it is also limited to what that person can read. See
[Agents](/documentation/agents) for how an agent's access is set.

**Admins** can read every collection when they work in the browser. On an
instance with super admin mode on, only super admins read other people's
private collections.

**Documents from SharePoint** follow the rule the admin chose for the whole
instance, called the *read model*:

- **Collection** (the default): everyone who can read the collection can
  read every document in it, as with uploads. The admin decides by sharing
  the collection.
- **Document**: each document is shown only to people who can open it in
  SharePoint, and who can also read its collection. SharePoint decides.

See [Which read model to choose](/documentation/admin-sharepoint#which-read-model-to-choose).

### Files in a chat

A document or image you attach to a chat is used in that chat. {{ brand }}
also keeps it in your Library as a private one-file item, so you can search
it later; nobody else sees it until you share it. A spreadsheet or other data
file you attach stays in the chat only.

A file the agent saves to the Library, and a document published as an
artifact, are new copies with their own access. Whoever saves or publishes
the copy decides who can read it, even when the original came from a
collection with fewer readers.

## Recipes

**Two teams, separate documents.** Make two collections (or ask the admin to
connect two SharePoint folders) and share each with its own team's group.

**Everyone can read it.** One collection, shared with *Everyone*.

**One extra group needs one document.** Share that document from its page.
The recipients can find it in the Library and in search. To let them browse
the rest of the collection, share the collection with them too.

**Let SharePoint decide.** The admin connects the SharePoint folders and
switches the read model to *Document*. Each collection is shared with
*Everyone*: people then see exactly the documents SharePoint lets them open.
Sharing a collection with a narrower group limits it further.

**Names must not be visible to anyone.** The admin turns on **Anonymize** for
that SharePoint folder. E-mail addresses, links and recognized names are
replaced before {{ brand }} stores anything. By default names are found by
patterns, which misses some; an operator can switch to detection by an AI
model, which finds more and costs AI tokens for every document. Use it
together with sharing, not instead of it.

**It must never be in {{ brand }}.** Do not upload it, and do not connect its
SharePoint folder. Content that was never indexed cannot be found.

## Limits of access and sharing

- **No exceptions inside a collection.** Access is per collection. A file
  shared on its own can be opened by more people, never by fewer.
- **Uploaded files do not follow their original.** A file uploaded from
  SharePoint by hand keeps the access of the collection you put it in, not
  its SharePoint permissions, and it does not update.
- **Copies on computers.** Anyone who can read a collection can have its
  search copy on their own computer. Under the *Document* read model,
  SharePoint documents are not copied there.
- **Names are visible.** A person who can read one document of a collection
  sees the collection's name and description. Do not put confidential
  information in them.
- **Two levels of detail in one SharePoint folder** (a full version for one
  group, a reduced one for others) exist, but an admin can set them up only
  through the API; there is no screen for it. Prefer two folders.
- **Documents can contain instructions.** {{ brand }} marks document text as
  data, not as a request from you, but a language model can still be swayed
  by what it reads. Read an approval card before you allow it. See
  [Documents are read as data, not instructions](/documentation/finding-data#documents-are-read-as-data-not-instructions).

## When you cannot see a file

If a collection or a document is missing for you, you most likely have not
been given access. There is no request button: ask the collection's owner or
an admin to share it with a group you belong to. Under the *Document* read
model, a SharePoint document is also hidden when you cannot open it in
SharePoint, or when you have not signed in to {{ brand }} with your
Microsoft account yet.

### From the command line (technical)

```bash
agnes collections create --name "Sales playbooks"    # a new collection, private to you
agnes collections upload <collection id> playbook.pdf
agnes collections list                               # the collections you can read
agnes collections search "<words>"                   # search their text
agnes admin grant create <group> collection <collection id>               # admin: share as Reader
agnes admin grant create <group> collection <collection id> --level edit  # admin: share as Editor
```


### Counts over filenames and document text

Ask your agent how many files in a Collection match a title, how many have identical
prepared content, or how often a whole word occurs in a series. You can specify
a date range using dates in the filenames, for example `2025-03-14`,
`20250314` or `14.03.2025`. If a matching title has an ambiguous or missing
date, the agent reports that the dated count is incomplete. The answer can group
files by month and show how many contain the word. Without a title, the
counts cover every file of the Collection, up to 256 files. One file that could not be read
for search, such as a rejected one, makes such a count incomplete. A Collection total covers
every matching file you can read there. A folder total requires checking file
IDs and paths against the complete inventory and counting only the matches in that folder.

For files with the same title, equal SHA-256 hashes confirm identical prepared
text. Files with different hashes may still be revisions of the same source.
The agent cites the original URL when available and otherwise identifies the file by its ID.

Use the plain title or the text inside the filename's markers in a search result,
omitting only the final prepared extension. For example, use `Travel Policy.docx`
for `Travel Policy.docx.md` and `Travel Policy` for `Travel Policy.md`.

The calculation uses your current visible inventory and the full prepared text
of each matching file. It works on already indexed files. If the agent cannot
verify coverage, it reports an incomplete result. The same operation is available
with `agnes collections document-counts` and the MCP tool `collections_document_counts`.

### How many documents mention something

Ask your agent how many documents mention a word or phrase, or to list every
one. The agent answers with the number of documents you can read that contain
it, names up to 50 of them with a passage from each, and tells you when the
number is incomplete, for example when some files have no searchable text, such
as spreadsheets or files still being processed. The number
counts documents that mention the words, not documents that are about the
subject. Words match whole and exactly, so a plural or another form is counted
only when the agent asks for it too. In rare cases a longer word split between two
passages of a file counts as its shorter part, so the number can be a little high.
On a very large set of files, counting a
very common word or a phrase of common words can run out of time, and the agent
then has no number to give. This is on unless your administrator turns it off.

From the command line, repeat the option for each form:

```bash
agnes collections search "incident" --count-mentions incident --count-mentions incidents
```

### Cited lists and totals from complete pilot tables

For pilot Collections with a verified source inventory, use
`agnes collections exhaustive-query` or the MCP tool `collections_exhaustive_query`
with your own account. It can list distinct values, sum amounts in one unit
or join related records and cites the source lines and revisions.
For supported connected XLSX workbooks, citations show the original worksheet
and cells. Direct UTF-8 CSV files and supported plain HTML tables cite their
source rows. Use the file name without `.csv` to select a CSV table, the
heading to select an HTML table and normalized headers to select columns.
For sums, use the normalized header name for the unit column.
For specific subjects, select a column with `--where-field` and repeat
`--where-value` for each exact name or ID. A complete result requires a
matching record for every requested value.

For original text or Markdown, an exact answer can rely on a Reviewed Evidence Manifest that an
administrator approved. The agent cites the original lines and relies on the reviewer to record every
relevant row. An exact answer needs evidence for the full set of documents you can read.
Mixed units, unverified conversions, unreviewed prose or changes in access
can make an answer incomplete. The agent withholds partial totals. After a new approval, ask an
administrator to refresh access for your account.

In a web conversation that you own and can keep private, ask your agent to prepare
a private document result. The agent can find the table and column names when an
administrator has published them for the Collection. An Approved Calculation
lets your agent use the approved scope and unit when you ask in ordinary language.
The agent can look for an approved list, total or relationship based on what you ask.
Approved totals of percentage rates can display the sum in percentage points.
Name the subjects you want included. When the card shows **Selected names**,
enter or verify the full names, one per line, and select **Confirm names and show result**.
The agent can prefill complete names you put in quotation marks in your question.
For other calculations, select **Show private result**. The agent makes the
conversation private before checking sources under your account and running
the calculation. Sharing is blocked even if no result appears. When several
fields identify a record, the result shows each field's original value. Expand
**Source rows** to see the cited text, line and revision. Only the calculation
request is saved in the conversation. Edits to selected names stay in the open card.
The result disappears after 30 seconds or when you leave the window. Open the
result again for a fresh calculation.
