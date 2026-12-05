---
title: "Admin guide: connecting SharePoint"
summary: The end-to-end path for SharePoint documents, from what to ask IT for, which folders to index and which read model to choose, to the first crawl and how permissions stay current.
section: For admins
order: 15
audience: admin
---

This page takes an admin from nothing to SharePoint documents that people
can search in {{ brand }}, and explains how access to them is decided. For
what to index and how to plan access in general, see
[Making files available](/documentation/files-and-access).

## How it works

- You connect a Microsoft 365 tenant once (a **connection**) and pick the
  sites, document libraries or folders to index (each one is a **scope**).
- Each scope you tick in the connect flow becomes its own **collection** in
  the [Library](/library), named `<connection name>: <folder path>`. Through
  the API an admin can also put many scopes into one collection, or merge a
  connection's collections into one later. Sharing is set per collection, so
  the scopes in one collection share their readers.
- A **crawl** reads the scopes, converts each document to text and indexes
  it. Later crawls read only what changed.
- People find the documents when they search or ask the agent, if they may
  read them. Who may read them depends on the **read model**: the collection
  sharing you set (*Collection*, the default) or SharePoint's own permissions
  (*Document*).

{{ brand }} only reads from SharePoint. It never changes a file or a
permission there.

## What to ask your IT for

Your tenant's IT does these steps; {{ brand }} cannot do them for you.

1. **An app registration in Microsoft Entra** for {{ brand }}, with the
   certificate {{ brand }} gives you. Generate it first (see
   [Connect step by step](#connect-step-by-step), **Generate certificate**):
   {{ brand }} keeps the private key and you download only the public
   certificate, a `.cer` file. Send that file to IT and ask them to upload it
   under the app registration's **Certificates & secrets**, then to send you
   back the tenant ID and the client (application) ID. The thumbprint
   {{ brand }} shows is the one Entra shows after the upload. Do not make the
   certificate yourself or ask IT for a private key. If the client insists on
   their own certificate, **Upload certificate** takes it with its private key
   as PEM (unencrypted, PKCS#8). A client secret is enough for indexing
   content, but the *Document* read model needs a certificate, and a secret
   expires, so use a certificate from the start.
2. **Read access to the sites you connect.** The recommended setup is
   Microsoft Graph `Sites.Selected` and SharePoint `Sites.Selected`, with the
   site role `read` granted on every site you connect (one grant serves
   both). The app then sees only those sites. It also cannot list them, so
   you add each site by its URL in the connect flow.
3. **For the *Document* read model**, also Microsoft Graph `User.Read.All`,
   and `GroupMember.Read.All` so that group changes arrive within minutes.
   Every person who should read SharePoint documents must sign in to
   {{ brand }} with their Microsoft account, so the instance needs Microsoft
   sign-in set up for the same tenant.
4. **Two answers about the sites**, needed before you use the *Document* read
   model: is *Restricted site access* or *Restricted content discovery*
   (SharePoint Advanced Management) used on them, and do they define custom
   permission levels without "Open Items"? {{ brand }} cannot read either
   setting; see [SharePoint read model](#sharepoint-read-model).

Change notifications from SharePoint also need the instance to have a public
HTTPS address. Without them, changes arrive only with the crawl schedule
(see [Keeping it current](#keeping-it-current)).

## Choose what to connect

Each scope has a document preparation profile. **Standard** keeps the existing
converter. **Docling on CPU** adds offline OCR for pages that lack usable text.
It uses the same text extraction for other PDF pages. The instance operator
installs the isolated CPU OCR worker. Without it or a matching staged result,
scanned pages that need OCR cause the file to report a conversion failure.
Anonymized scopes still anonymize the prepared text before indexing.

Changing between Standard and Docling causes the next scheduled crawl to revisit the
connected scope. Later crawls prepare new or changed files. A previously
saved GPU choice now uses the CPU worker. The instance operator can use
separate GPU processing for the first batch and stage its results for that
crawl. The crawl verifies the staged results against the current files.

Connect the folders that hold finished documents people rely on: policies, a
project library, a knowledge base, contract templates. Avoid connecting a
whole site full of everyone's working files: drafts and old versions make
answers worse, and the crawl takes longer.

- **Pick the parent folder, not each subfolder.** A scope covers every
  folder inside it, including folders created later. One scope per
  subfolder leaves out every folder added after you picked them. With
  **Suggest the parent folder as a SharePoint scope** on in
  [Instance settings](/admin/server-config) (off by default), the Scope step
  suggests the parent once three or more, and at least half, of its
  subfolders are scopes: its **Use … instead** button picks the parent and
  removes the subfolder scopes you picked. Keep separate scopes only when
  the subfolders need different groups.
- **Plan collections by audience.** Under the *Collection* read model,
  everyone who can read a collection can read every document in it. If two
  groups must not see the same documents, put them in two scopes with two
  separate collections.
- **Files with their own permissions.** Under the *Collection* read model, a
  file that SharePoint shares with fewer people than its folder is still
  readable by every reader of the collection. The connect flow marks such
  folders *Unique permissions*. If such files matter, leave those folders out or use the *Document*
  read model.
- **Old files.** *Crawl files modified since* on each scope leaves out
  documents not changed since a date.
- **Names.** **Anonymize** on a scope replaces e-mail addresses, links and
  recognized names before {{ brand }} stores anything, for everyone. The
  default detector (`extraction.anonymization.detector: regex`) is free but
  finds names only by pattern; the `llm` detector finds more, sends every
  document to the AI model and costs about $5 per 1,000 documents at the
  default model. A document that cannot be anonymized is left out, never stored
  as it was. It is masking, not access control.
- **What is skipped.** The crawl skips video, audio, program files, fonts,
  Visio, SVG, Power BI and similar files, and files over 50 MB. Change the
  size in [Instance settings](/admin/server-config) → **Largest file to
  index** (`extraction.crawler.max_file_mb`, 0 means no limit).
- **Slow files.** One file may take 5 minutes plus 20 seconds per MB to
  convert, up to 30 minutes, and then counts as failed. Change the base in
  **Per-file conversion time** (`extraction.crawler.item_timeout_s`).
- **Scans.** A scanned PDF is read by scan OCR
  (`extraction.scan_ocr.enabled`, on by default when a model credential is
  configured; it sends each page of a
  PDF without a text layer to the AI model, so set it to `false` to keep
  pages on the instance).

## Which read model to choose

The read model is one setting for the whole instance: **How SharePoint access
is decided** (`sharepoint.read_model`) in
[Instance settings](/admin/server-config), under Privacy, among the advanced
settings. Its two options are *Collection model* and *Document model*.

| | **Collection** (default) | **Document** |
|---|---|---|
| Who decides who reads a document | You, by sharing each collection with groups | SharePoint: a person reads a document only when they can open it there (and can read its collection) |
| Sign-in | Any sign-in method | Microsoft sign-in for every SharePoint reader; people who sign in another way see no SharePoint documents |
| What IT must grant | Site read access | Site read access, a certificate, `User.Read.All`, `GroupMember.Read.All` |
| Setup | Connect, share, crawl | Also a permission walk of each library and a check of the two site questions above |
| Files with narrower permissions than their folder | Readable by every reader of the collection | Hidden from people SharePoint does not let open them |
| A permission change in SharePoint | Has no effect; you change the sharing | Usually arrives within minutes |
| Laptop copies (`agnes pull`) | Shipped to every reader | SharePoint documents are not shipped |
| App-state database | Any | Postgres only |

**Recommendation.** Start with *Collection* when all readers of each folder
may see everything in it, which is common for policies and shared knowledge
bases. Choose *Document* when folders mix audiences, or when the rule must be
"people see in {{ brand }} what they can open in SharePoint". You can switch
back to *Collection* at any time.

Under *Document*, share each SharePoint collection with *Everyone* to mean
"SharePoint decides". Sharing it with a narrower group limits it further.
Also note that an admin in the web chat sees only what SharePoint allows
them, while the browser pages still show an admin everything.

## What must be in place for SharePoint permissions to apply

Taking over SharePoint's own permissions, so that people see in {{ brand }}
what they can open in SharePoint, is the *Document* read model. {{ brand }}
only reads the permissions; it never changes them in SharePoint. All of the
following must hold. With the *Document* model on, a missing item (3 to 6)
hides documents instead of exposing them. Left at *Collection* (2), permissions
are read but not used, and everyone who can read a collection reads all of its
documents.

| # | What | Why | Set up or check |
|---|---|---|---|
| 1 | **Postgres app-state database** | SharePoint permissions and memberships are stored there. On any other backend, saving the *Document* model is refused with `requires_postgres_backend`. | Ask whoever runs the instance. |
| 2 | **Read model set to *Document*** | The default *Collection* model reads permissions but does not use them. | **How SharePoint access is decided** in [Instance settings](/admin/server-config) → Privacy. |
| 3 | **An app with a certificate and read access** | Reading permissions and group members. Needs Microsoft Graph `Sites.Selected` and SharePoint `Sites.Selected` (site role `read`), `User.Read.All`, and `GroupMember.Read.All` for group changes within minutes. {{ brand }} cannot read whether the sites use *Restricted site access*, *Restricted content discovery* or permission levels without "Open Items", so IT confirms they do not (see [SharePoint read model](#sharepoint-read-model)). | [What to ask your IT for](#what-to-ask-your-it-for), points 3 and 4; `agnes admin sharepoint access consent-check <connection-id>`. |
| 4 | **Microsoft sign-in, and every reader signed in once** | A person is matched to SharePoint through the Microsoft account linked to their account, which is linked at their first Microsoft sign-in. Someone who never signed in with Microsoft has no link and reads no SharePoint document. | Set up Microsoft sign-in for the same tenant; ask each person to sign in once. |
| 5 | **A permission walk of every connection** | It loads who may open each folder and file. A library that was never walked is hidden from everyone. Nothing is walked until you start it. | Start it with `agnes admin sharepoint access walk <connection-id>`, or, with the *Document* model on, *Read permissions now* on the connection's card. |
| 6 | **Change notifications** | They make permission and group changes arrive within about a minute or two. They need a public HTTPS address for the instance, and the connection's webhook secret and subscriptions. Without them, changes still arrive, but later: from the next 5-minute check up to about 2 h 15 min for an Entra group change without `GroupMember.Read.All` (at the default `membership_refresh_interval_hours`, which sets that time), and a large library can need a re-walk (about 45 minutes per million items). Each change type is in *How changes arrive* and *How membership changes arrive* under [SharePoint document permissions](#sharepoint-document-permissions). | [Keeping it current](#keeping-it-current); `agnes admin sharepoint access status <connection-id>`. |
| 7 | **The collection shared with *Everyone*** | A person must also be allowed to read the collection. *Everyone* means "SharePoint decides"; a narrower group limits it further. | **Edit sharing** on the source card. |

`agnes admin sharepoint access status <connection-id>` shows for each library
whether it is ready, the existing membership snapshots that are stale, never
completed or disabled, and the state of change tracking. A person who never
signed in with Microsoft has no snapshot and is not counted there. How each
change travels, and what hides a document, is in
[SharePoint document permissions](#sharepoint-document-permissions).

## Connect step by step

1. **Turn it on.** In [Instance settings](/admin/server-config), turn on
   **Read documents from SharePoint** (`sharepoint.enabled`). If the server
   operator set it for the server, the setting is theirs to change. The
   crawls run in the server's extraction service; if a crawl never starts,
   ask whoever runs the server.
2. **Connect.** On [Data sources](/admin/data-sources) choose **Add
   source**, then **SharePoint** and **Continue**. If **Connection method**
   appears, choose **Connect a SharePoint tenant**. Name the connection and,
   under **Credential**, keep **Generate certificate**: {{ brand }} creates
   the key pair, keeps the private key in its vault and downloads only the
   public certificate (a `.cer` named after the connection) to your computer.
   - **No IDs from IT yet:** leave **Tenant ID** and **Client (application)
     ID** empty and choose **Generate certificate**. Send the `.cer` to IT.
     When they send back the IDs, open **Connect SharePoint** again, pick the
     connection under **Continue an existing connection** and enter them.
   - **IDs already known:** fill them in and choose **Connect**. The `.cer`
     downloads and the next step names it; the folder tree loads once IT has
     uploaded it and granted consent.

   **Upload certificate** is for a client who brings their own certificate and
   private key. **Server certificate** is listed only when the server's
   operator has provided a certificate in its environment. To replace a
   generated certificate, open the connection, choose **Update…** under
   **Credential** and **Generate and replace**; the connection stops working
   until IT uploads the new one. **Download certificate** there gets the
   current one again, and **Upload your own certificate instead** in the same
   dialog takes a certificate the client made.
3. **Scope.** If the app has `Sites.Selected`, add each granted site under
   **Add a site by URL** first. Then tick the sites, libraries or folders to
   index. Each scope you tick in the connect flow becomes its own
   collection. An admin can also put several scopes into one collection
   through the API, or merge them later. Set **Anonymize**
   where you need it. Choose **Continue to share**.
4. **Share.** Pick the groups for each scope, and set **Crawl files
   modified since** if you want to leave out old files. A scope with no group
   is indexed, but nobody except admins sees it. Choose **Share & finish**.
5. **Run the first crawl.** Finishing the flow does not start a crawl. On
   the source card, choose **Run now**, or set a schedule: **Document crawl
   schedule** in [Instance settings](/admin/server-config) for all
   connections (empty by default, which means no scheduled crawl), or **Crawl
   schedule** in the connection's settings. A first crawl of a large library
   can take hours; it stops after a time limit and continues with the next
   run.
6. **Check the result.** The source card shows the run and its errors.
   `agnes admin sharepoint completeness <connection-id>` compares the number of
   documents in SharePoint with the number indexed, and `agnes admin
   sharepoint breakdown <connection-id>` lists what is missing by file type and
   reason. The completeness report (also **Completeness** on the source card)
   lists **uncovered folders**: a folder next to two or more folder scopes
   that is not a scope itself. {{ brand }} never crawls it. This is how a
   folder created after you confirmed the scopes shows up; add it as a scope
   to crawl it. Then sign in as a person who is not an admin (an admin reads every
   collection) and ask the questions your users will ask.
7. **Optional: the *Document* read model.** Check the app's permissions
   with `agnes admin sharepoint access consent-check <connection-id>` and
   start the first permission walk with `agnes admin sharepoint access walk
   <connection-id>` (the *Document permissions* panel and its buttons appear
   on the source card only after that). Wait until every library is *ready*,
   then switch the setting. See [SharePoint document permissions](#sharepoint-document-permissions)
   and [SharePoint read model](#sharepoint-read-model) below.
8. **Optional and deprecated: facts for the knowledge graph.** The ontology no
   longer takes part in a crawl: documents are converted, chunked and embedded
   without it, and the ontology helps search at question time instead (see
   [How the ontology helps search](/documentation/ontology-search-map)). This
   step stays only until that replaces it. **Extract facts from
   documents** in [Instance settings](/admin/server-config) (off by default,
   and it also needs the node graph turned on) reads every document with an
   AI model and records the entities it mentions. It is the one step that
   spends AI tokens on every document. It is one setting for the whole
   instance: once it is on, it runs after every crawl of every connection,
   so turn it on while only a small scope is connected. To try it first, run
   `agnes admin sharepoint facts-extract <connection-id> --doc-id <id>`: that
   reads only the documents you name and works with the setting off.
   With the setting on and no ontology saved yet, a crawl still ends as
   succeeded: the extraction pass is skipped, nothing is spent, and the
   source card says it is waiting for an ontology. Build one on the
   [Ontology](/admin/ontology) page; once it is saved, the next pass reads the
   documents. Saving it does not start a pass by itself. The explicit
   `facts-extract` command still refuses until an ontology exists.

### What fact extraction reads, and what limits it

- **An edit never re-reads anything by itself.** A change to the ontology or
  the extraction prompt, or a new AI model, reaches new and changed documents.
  Documents already read stay as they are, including when an upgrade changes
  the default model or prompt. **Claim extraction** on the source shows how
  many documents were read under an older version.
- **A re-read is your choice.** **Re-read documents** on the source, or
  `facts-extract <connection-id> --reread`, shows the document count and
  estimated cost and starts only when you confirm. It needs **Extract facts
  from documents** on.
- **A pass can be skipped during a trial or re-read.** Only one can run on a
  connection at a time, so a corpus pass that comes up during one does not run.
  Nothing is lost: the source says a pass was skipped and how many documents are
  waiting. The next pass reads them, or use **Run claim extraction**.
- **Documents per fact pass** in [Instance settings](/admin/server-config)
  limits one pass, whatever started it (1000 by default, 0 for no limit). Past
  it the pass stops and the source shows "N documents left, limit reached". The
  next pass picks up from there.
- **A start date** keeps older documents out. With **Start fact extraction
  from a date** on in Instance settings (off by default), `agnes admin
  sharepoint facts-config <connection-id> --extract-since 2026-11-10` makes
  that connection read only documents changed in SharePoint on or after the
  date. Otherwise turning extraction on reads every document never read
  before, oldest first. Older documents are not read and are not counted as
  waiting. `--clear-extract-since` brings them back. A trial on named
  documents still reads them.
- **Daily spend cap** in Instance settings stops extraction for the rest of the
  UTC day once it has spent the amount you set, across every connection. It is
  on by default at 50 US dollars a day; set another amount, or 0 for no cap.
- **Read long tables in parts** in Instance settings (off by default) reads a
  long table, such as a price list, one table part (a run of rows) at a time. Read in one go,
  a table of a few hundred rows is cut off halfway and the rest of its rows
  produce no facts. Each table part starts with the document's opening text and the
  table's header row, and the facts of all table parts are kept under the one
  document. **Rows per table part** (50 by default) and **Characters per table
  part** (10000 by default) set how big a table part is. A document read in parts
  costs more, mostly because its later rows now produce facts, and it counts as
  read only when every table part was. A table part whose rows yield no facts
  is read once more, and if it is still empty the run's report counts it under
  empty table parts.
- **Relationships from table rows** in Instance settings (off by default) reads
  a table row as a statement. When a row names both ends of a relationship in
  your ontology, such as a deal and its client, extraction records that
  relationship and quotes the row as its evidence, for every row of the table.
  Off, two names in one row are treated as mentioned together, and no
  relationship is recorded. A column header that names some other relation,
  such as a competitor, records none. Documents already read get the rule only
  when you read them again.
- **Revised table row rule** in Instance settings (off by default) replaces
  the rule above, whether or not it is on. A column header that only names the
  kind of thing in its column, such as Material, fits every relationship your
  ontology has between those kinds. A relationship that records something
  negative, such as a material trialled and not adopted, is recorded only when
  the row, its header or the document says so. When exactly one other
  relationship fits, the row records it; when two or more fit and the header
  doesn't say which, the row records none. Documents already read get the rule
  only when you read them again.
- **Ask again about short table replies** in Instance settings (off by default,
  needs **Read long tables in parts**) reads a table part once more when its
  reply yields facts from fewer than half of the rows that can state one: rows
  of a table whose header names two kinds of thing your ontology relates, or a
  kind of thing and one of its attributes. A table short enough to read whole
  counts as one table part, and its first read is unchanged. **Table re-asks per
  document** (2 by default) and **Table re-asks per pass** (200 by default) cap
  how many are made, and the run's report counts table parts asked again and
  re-asks skipped by the cap.
- **Attribute types and allowed values** in Instance settings (off by default)
  shows extraction each attribute of your ontology with its type, its allowed
  values and its description, instead of its name alone, so attributes that
  differ only in their values are no longer confused. An attribute can take
  its values from a named list under the ontology's `controlled_vocabularies`
  with `vocab: <name>`. A value outside the list is still kept, and the run's
  report counts it per attribute under off-vocabulary values. Documents
  already read get the longer prompt only when you read them again.
- **Coverage manifest** in Instance settings (off by default, on for a new
  instance created from the instance module) records, for each
  document extraction reads, what it said that no kept fact holds: table rows
  no fact ties, and amounts, ids and person names no fact holds. It stores
  positions in the document and counts, never the document's text, and it
  costs no model call, and it is kept under the document's own access rule.
  This release shows admins counts only. The run's report counts documents flagged, rows untied and flags
  by kind, and the extraction page shows documents flagged and rows untied
  next to the facts count.
- **Coverage second pass** in Instance settings (off by default) acts on that
  manifest. For each document whose table rows or amounts were left unheld,
  extraction makes one more model call over only those lines, with the
  document's opening and the facts already kept for them, and keeps what it
  finds under the same quote check. It runs only while **Second pass spend
  cap** is above 0, the most one extraction pass may spend on it. An amount
  that no attribute of its entity types could hold isn't sent; it's counted
  as an ontology-gap candidate, a sign the ontology needs a field. The run's
  report shows the spend, the documents sent and the facts added.

## Keeping it current

- **Set a crawl schedule.** Nothing is read again after the first crawl
  until a crawl runs. **Document crawl schedule** is empty by default, so set
  it (for example `every 6h`) or a connection's own **Crawl schedule**.
  Each crawl reads only what changed, including deleted files.
- **Change notifications** start a crawl within minutes when a change can
  touch a scoped folder. Under the *Document* read model {{ brand }} sets
  them up by itself. Under the *Collection* read model, create the
  connection's webhook secret with `agnes admin sharepoint webhook-secret
  rotate <connection-id>`; the subscriptions follow (within a day, or at once
  with `POST /api/admin/sharepoint/connections/<connection-id>/subscriptions/ensure`).
  Both need the instance's public HTTPS address. Crawls started this way are
  spaced at least `extraction.webhook_min_interval_s` seconds apart (default
  300, `0` for no spacing).
- **Deleted files.** A crawl that lists a folder from scratch (the first
  crawl, a resync) also catches every file deleted in SharePoint that a
  change-only crawl missed.
- **A folder now.** Every reader of a collection can reindex one of its
  folders from the Library; see
  [Bringing a SharePoint folder up to date](/documentation/finding-data#bringing-a-sharepoint-folder-up-to-date).
  That runs apart from the background sync and never interferes with it, so
  a stuck sync still needs an admin. Under the *Document* read model only a
  reader who can also open the folder in SharePoint may reindex it, and
  reindexed files stay hidden until the next permission check. Once a
  permission walk has been started for the connection, a reindex's Graph
  calls share the connection's rate budget with the permission walk and
  refresh.
- **A crawl that stopped.** Every admin gets a **SharePoint crawl** item in
  *Needs you* in the Inbox when a connection has gone more than 24 hours past its scheduled
  crawl without one completing.
- **More folders, other groups.** The source card's **Add folders** adds
  scopes, and **Edit sharing** changes the groups.
- **New folders are not added by themselves.** A crawl reads only inside
  the scopes you confirmed. If you confirmed one scope per folder (for
  example one per customer folder), a folder created next to them later is
  never crawled. **Completeness** on the source card, or `agnes admin
  sharepoint completeness <connection-id>`, lists these as **uncovered
  folders**. Add the ones you want with **Add folders**. A scope on
  the parent folder covers every new subfolder instead.

## Letting the client's IT register sites

When your tenant grants the app one site at a time (Sites.Selected), {{ brand }}
cannot find the granted sites itself. Your IT's onboarding script can tell
{{ brand }} about each site it grants or revokes, with a token that can do
nothing else. This needs `features.sharepoint_site_registration` on.

1. Create a service account for the script, then name it on the connection
   with the groups that should read each new site:
   `agnes admin sharepoint site registration <connection-id> --service-account <id> --group <group-id>`.
2. Mint its token on **Admin → Users**: open the service account, choose
   **Mint token**, pick the kind **SharePoint site registration** and the
   connection. The token can only add, remove and list that connection's
   sites. Copy it and give it to your IT; it is shown once.
3. The script calls `POST /api/sharepoint/connections/<connection-id>/sites`
   with the site's URL after it grants the site, and `DELETE` with the same
   URL after it revokes it. You can do the same with
   `agnes admin sharepoint site add|remove|list`.

A site the app is not granted is refused, so the token cannot widen access.
Each new site gets its own collection, named after the site and shared with
the groups you named, and the next scheduled crawl reads it. Until you name at
least one group, registering a site is refused, so no site is ever visible to
admins only.

Removing a site deletes its documents, their text, the facts drawn from them
and its collection from {{ brand }}; this cannot be undone. The same happens
when a crawl finds a registered site refused and SharePoint confirms, on a
second lookup, that the grant is gone. A slow or failing SharePoint never
causes it.

## Removing a connection

Removing a SharePoint connection also removes its document permission data and
purges the documents it synced: their text, the stored files and the facts drawn
only from them are deleted in the background, and the collections are deleted
with them. A collection that still holds a file someone uploaded by hand stays in
the Library with just those files: under the *Collection* read model the groups
you granted it to keep reading it, under the *Document* read model only admins do.
A collection another SharePoint connection still uses is left as it is.

## SharePoint documents pilot

When **SharePoint with reader access** is enabled for your instance, open
[Data sources](/admin/data-sources), choose **Add source**, then select **SharePoint**
and continue. If **Connection method** appears, choose **Use an existing SharePoint folder**.
Choose an existing SharePoint connection and one of its eligible folders.
Enter the SharePoint site hostname and the Entra application client ID, then select a separate
destination collection for the pilot. The ordinary SharePoint connection continues its own crawl.
When the ordinary SharePoint crawler is disabled, you can still select eligible folders that
were already confirmed on an existing connection.
Pick a folder with supported documents within the instance's size limits. If a visible file cannot
be verified or prepared, the refresh stops before making any files from that run available.

Under **Reader access**, select the team member and enter their linked Entra object ID. Ask your
identity administrator to provision the client secret and a delegated refresh token for that person
with Microsoft Graph `Files.Read`, `User.Read` and `offline_access`. Enter those credentials in
the reader form and run a refresh. Confirm that the member can read both the original and the
destination collection. Each reader's search results follow the files SharePoint allowed that account
to open during its most recent verification. The verification lasts five minutes, and a new refresh
can temporarily suspend access while it checks the folder.

## SharePoint read model

This applies only when you have connected SharePoint. The **SharePoint read
model** setting ("How SharePoint access is decided", `sharepoint.read_model`,
under Privacy in [Instance settings](/admin/server-config)) decides what a
person's right to read a SharePoint document is based on. It has two values.

- **`collection`** (the default): a SharePoint document is readable by
  everyone who can read the collection it sits in, as before. Nothing
  changes until you switch.
- **`document`**: the right to read is decided per document, by who may
  open it in SharePoint. A person sees a SharePoint document in knowledge
  search, collection search, file lists, previews, raw files and chat
  document links only when all of these hold:
  - they signed in with their Microsoft account through the SSO sign-in,
    and their Membership Snapshot is complete and younger than
    `sharepoint.access.max_age_hours`;
  - the document's ACL Binding is verified, and its ACL Set, read by a
    completed Permission Walk within the same limit, names them or a group
    they belong to;
  - they may read the collection it sits in. A SharePoint collection
    granted to *Everyone* means "SharePoint decides"; granting it only to a
    narrower group restricts it further, on top of SharePoint.

  A collection in which a person can read no document is not listed for
  them at all, every file count they see counts only documents they can
  read, and the SharePoint folders a collection's source names are only
  those that hold a document they can read. Documents of a library with no completed walk, or whose permission
  data is older than the limit, are hidden from everyone; the connection's
  *Document permissions* panel shows such a library as *not ready*. Search
  snippets of a collection with audience classes follow the same rule as its
  previews. In the knowledge graph an entity exists for a person only when
  they can read at least one document it comes from; otherwise it answers
  like an unknown entity, also when an admin has revealed it. Every name
  shown for an entity (search, entity pages, Library facets and the entity
  filter) comes from a document the person can read. The exception is an admin signed in through the browser, or using
  a credential with full access, who reads everything; an admin's credential
  limited to the data stack is checked like anyone else's. Documents that did
  not come from SharePoint, such as uploads, stay visible to their usual
  readers. Once a library's first walk has completed, {{ brand }} keeps its
  permissions and everyone's memberships current in the background (see
  *How changes arrive* and *How membership changes arrive* under
  [SharePoint document permissions](#sharepoint-document-permissions)).

**Lists of one relationship type in the knowledge graph.** In `document` mode,
a list of one relationship type that names no entity, such as the Knowledge
Map's overview or the `graph_edges` tool, checks each relationship against the
person's documents. For a person who can read only a few relationships of a
large type, that list can run past the time limit. Such a list starts from that type's own
relationships instead. The answers are the same, and the
list stays within the limit. For a person who can read most of a large type, it
is a few seconds slower. It has no effect in `collection` mode.

**Exact answers from the knowledge graph.** In `document` mode, exact counts,
sums and averages (`graph.exact_answers`) are refused unless **Exact answers
when permissions are read per document** (`graph.exact_answers_document_mode`,
under Knowledge → Knowledge Graph in [Instance settings](/admin/server-config),
off by default) is on too. With it on, each number is worked out over the facts
whose documents the person can open. It answers only while the graph's
visibility mode is `any_evidence`, the default. Under `all_evidence` exact
answers stay refused, because checking every piece of evidence against each
person's documents doesn't finish in time for someone who can open most of
them. The first answer about a large subject, such as every client using a
common tool, can run past the time limit before {{ brand }} has it cached; the
person gets no number, never a partial one, and a retry answers.

**Content built from SharePoint documents follows the documents.** In
`document` mode {{ brand }} remembers which SharePoint documents each piece of
derived content was built from, and shows it only to a person who can read
every one of them:

- a **digest** answers *not found* to anyone who cannot read all its source
  documents. When a source document leaves the digest's collections, the next
  regeneration starts from scratch instead of building on the previous text;
- a **company memory item** learned from conversations is delivered only to
  people who can read every SharePoint document those conversations used. A
  proposal still applies automatically under `approval_policy: auto`, but only
  once {{ brand }} knows which documents its conversations used; until then it
  waits for a domain owner. Items that already existed when {{ brand }} began
  recording which documents a conversation used are delivered without this
  check;
- an **agent memory note** written in a conversation that used SharePoint
  documents is loaded, listed and counted only for people who can read those
  documents. Notes that already existed when {{ brand }} began recording
  which documents a conversation used load without this check;
- knowledge learned from a session on an analyst's laptop, and a note written
  outside a {{ brand }} conversation (for example by Claude Code with `agnes
  memory notes add`), are delivered as before, like tables. {{ brand }} cannot see which
  SharePoint documents such a session read, so this content is not checked
  against document permissions;
- **`agnes pull`** ships knowledge packages without SharePoint content. A
  package built before the switch is refused (`sharepoint_package_withdrawn`)
  until the next packaging run rebuilds it, and `agnes pull` removes the old
  copy from the laptop.

In `collection` mode all of these behave exactly as before.

An answer in a Slack or Teams channel never uses a collection read in `document` mode, because everyone in the channel reads the answer; people ask in a direct message (in Teams, a 1:1 chat) instead.

**Not everything follows the document permissions yet.** Some features,
mostly those that build something new from many documents, do not yet follow
each person's SharePoint permissions in every case:

- an agent's triggers and schedules run with the agent owner's access;
- a chat that continues after a person lost access still has its earlier
  answers;
- memory review shows domain owners and admins the text of proposals and items
  without the document check, and a proposal that contradicts existing items
  copies their text into a decision request for the domain's owners and
  voters;
- a chat file saved to the Library and a file published as an artifact are
  new content with their own access: whoever saves or publishes the copy
  decides who can read it;
- admin views of conversations (session transcripts, session analysis, the
  conversation export) show document passages from tool results;
- a person who can read one document of a collection sees the collection's
  name and description in full; for a collection created from a SharePoint
  scope they carry that scope's folder path;
- an admin who paused admin mode still reads everything, unless **Paused admin
  mode also applies to reads** is on in Instance settings, in which case they
  read documents as their groups allow while the pause lasts;
- a document whose SharePoint origin is not proven follows only the
  collection rule.

**Restricted site access and restricted content discovery are not
enforced.** SharePoint Advanced Management can limit a whole site to some
groups or hide it from search. {{ brand }} cannot read either setting with
read-only consent, so it treats a site as unrestricted: a file there is
readable in {{ brand }} by everyone its own permissions name, even when the
site policy would stop them in SharePoint. Before you switch to `document`,
confirm with your tenant's IT that neither policy is used on the connected
sites.

**Custom permission levels without "Open Items" are not hidden.** A site
can define its own permission level. SharePoint may report a level without
"Open Items" as read, and {{ brand }} may then let the people who hold it
read the content. The document-permissions panel of the connection lists
every site that defines such a level; before you switch to `document`,
discuss with your tenant's IT how that level is used.

Before the switch to `document`, {{ brand }} has to know which existing
documents came from SharePoint. A background job works this out for every
document, including documents that were moved to another collection and the
files inside an archive. The first save starts that job and is refused with
`sharepoint_origin_classification_pending` while it still has documents
to go through; save again a few minutes later. A document counts as coming
from SharePoint when it was read from SharePoint, sits in a collection that is
a scope of any SharePoint connection, has no source and sits in a collection
that holds documents read from SharePoint, or is a file inside such a
document. Any other document keeps its usual readers. The save is also refused on an
instance that does not run on Postgres. Switching back to `collection` is
never refused, and saving other settings while `document` is already on is
never refused.

**What the switch to `document` starts** for every SharePoint library whose
permissions have been walked (see
[SharePoint document permissions](#sharepoint-document-permissions)),
within about 5 minutes:

- {{ brand }} starts reading the library's content changes itself from the
  current moment, and runs one extraction of the connection to pick up
  anything that changed just before, so nothing is missed;
- the connection's notification subscriptions are deleted and created again
  with permission changes included; a notification that arrives in those
  seconds is picked up by the 5-minute check. A connection that has no
  subscriptions yet gets its webhook secret and its subscriptions from the same
  5-minute check, as long as the SharePoint receiver is on and the instance has
  a public HTTPS URL; without them a warning is logged and the next check
  tries again, and permission changes arrive only through the 5-minute check
  meanwhile. A connection whose secret an admin deleted
  (`agnes admin sharepoint webhook-secret delete <connection-id>`) is left
  alone until a new secret is rotated in;
- the connection's webhook secret moves into the vault; rotating it
  afterwards no longer shows the new value.

**Switching back to `collection`** returns content to the previous path: the
subscriptions are created again without permission changes, and the first
extraction after the switch may list each library in full once, because its
place in the change list has expired by then. Documents that did not change
are not downloaded again. The webhook secret stays in the vault, and rotating it afterwards still writes the vault and does not show the new value.

## SharePoint document permissions

This applies only when you have connected SharePoint. To decide per document
who may read it, {{ brand }} reads the permissions of every SharePoint
document it holds and the group memberships of everyone who signs in with
Microsoft. In the `collection` read model it only reads and shows them;
in the `document` read model search and collection reads use them (see
above).

**What the app needs from Microsoft.** The SharePoint connection's app
registration needs read-only consent: Microsoft Graph `Sites.Selected` and
SharePoint `Sites.Selected`, both with the site role `read` on every
connected site (one grant serves both), plus Microsoft Graph
`User.Read.All`. For group changes to arrive within minutes (Membership
Change Tracking, below) it also needs Microsoft Graph `GroupMember.Read.All`;
if you granted it to the app of an Entra group source, grant it to the
SharePoint app too, or use one app registration for both. The connection must
use a certificate: SharePoint does not accept a client secret for these reads.
`agnes admin sharepoint access consent-check <connection-id>` tests each of
these and shows which one answers; once the panel below is shown, *Check app permissions* on the connection's
card does the same.

**Permission walk.** `agnes admin sharepoint access walk <connection-id>`
starts a **Permission Walk** of every SharePoint library the connection's
scopes cover; once the panel below is shown, *Read permissions now* on the
connection's card does the same. It lists the library once, finds every folder and file with its own
permissions, reads who may open each of them (each such list is an **ACL
Set**) and links every document {{ brand }} holds to the ACL Set that applies
to it (an **ACL Binding**). A large library takes about as long as listing it
in Microsoft Graph, for example 45 minutes for a million items. Walks run one
at a time, and nothing is walked until you start it. A walk works in short
steps of under a minute and keeps its progress, so other background jobs
run between the steps, and a walk interrupted by a restart continues where
it stopped.

**First load of a scope.** On a connection in document mode, a scope on a library that has never been walked
has no documents yet: the content delta only reads changes, and a crawl of the whole connection would stall the
libraries that are already in sync.
With `features.sharepoint_scope_load` on (the default; an admin can turn it off in the admin server config),
`agnes admin sharepoint scope load <connection-id> <scope-id>` loads it without a crawl: it walks only that scope's
library, then the content delta lists the library once and ingests what the connection's scopes on it cover. The
listing keeps its place, so an interrupted load continues where it stopped, and the other libraries keep syncing
meanwhile. Run it again to see the job that is already queued. It applies to folder and library scopes (not to a
scope on a whole site), and `drive_already_managed` means the library was already walked, so nothing starts. Files of a
scope added later on an already walked library are brought in with `agnes collections reindex-folder`.

**Membership snapshots.** After the first walk, {{ brand }} keeps a
**Membership Snapshot** of every person who has signed in with their
Microsoft account through the SSO sign-in: their Entra groups, the Microsoft
365 groups they own and whether their account is enabled. It also keeps the
members of each SharePoint site group. In the `document` read model a new
person gets a snapshot seconds after their first sign-in, and a sign-in with
a snapshot older than `sharepoint.access.membership_refresh_interval_hours`
renews it; otherwise a new person gets one within about 15 minutes. Each person's snapshot is renewed
once it is older than `sharepoint.access.membership_refresh_interval_hours`,
and site group members are read again every 15 minutes. A person whose
Microsoft account was deleted gets an empty snapshot at the next renewal and
reads nothing. In the `document` read model, a
library with change notifications also refreshes the site groups of its site
when a notification arrives, at most once per site every 30 seconds, so adding
a person to a SharePoint site group or removing one takes effect within about
two minutes instead of at the next scheduled refresh.
If a refresh fails, even when
Microsoft cannot be reached at all, the last complete snapshot is kept and the
failure is shown as `last_attempt_failed` under site groups and membership
snapshots.

**When the panel appears.** The *Document permissions* panel and its
buttons are on a SharePoint connection's card in
[Data sources](/admin/data-sources) only once a walk of the connection has
started (it is running or has finished) or the `document` read model is on. Until
then the card looks as before; start the first walk from the CLI as above.
`agnes admin sharepoint access status <connection-id>` shows the same
figures as the panel.

**What the panel shows.** *Document permissions* on the connection's card
lists, per library, the last walk and how long it took, the ACL Sets that
were read and any whose read failed, and how many documents are linked.
It also counts:

- **Ignored permission entries**: entries that give nobody access in
  {{ brand }}, because {{ brand }} cannot tell who they mean (a SharePoint group
  whose members only its members may see, an unknown kind of entry, or a
  permission level that does not allow opening the document). The other
  entries of the same document still count. Each one is written to the log
  with the site, library, item and permission ids; a person's login is
  masked there (`i:0#.f|membership|j***@example.com`), and the full value is
  kept with the entry. An entry of the kind `siteUser:login` is usually a
  person whose account was deleted in Entra (often a former site collection
  admin, whose entry is then on every item) or a guest who has not accepted
  the invitation yet. That person cannot open the document in SharePoint
  either, so nothing is missing. You do not need to do anything; to clean it
  up, remove the old permission or site collection admin in SharePoint.
- **Redeemed organization links**: files and folders in SharePoint whose
  organization-wide link someone has opened, the {{ brand }} documents those
  links cover (a link on a folder covers the documents that inherit its
  permissions), and how many people opened them. SharePoint keeps such people
  as readers, but its search does not show them the document, and neither
  does {{ brand }}. To give them access in {{ brand }}, share the document
  with them directly in SharePoint.
- **Custom permission levels without "Open Items"**, per site. Such a site
  is not hidden; see the warning above.
- **SharePoint documents with no binding**, among them documents that have
  no SharePoint source id, which a walk cannot find. They stay hidden once
  the `document` read model is on.
- **Readiness**: each library is *ready* once a walk has completed within
  `max_age_hours`, and *not ready* otherwise; a scope that was never walked
  is listed as *not ready* too. The panel counts the documents hidden in the
  `document` read model because no ready library covers them. A library of
  a site scope that was never walked is not listed by name, but its
  documents are counted there.

**How changes arrive.** Once a library's first walk has completed,
{{ brand }} keeps its permissions current without another walk: every 5
minutes it reads the library's permission changes and applies them to the
ACL Sets and ACL Bindings, and re-reads the permissions of every ACL Set
older than `sharepoint.access.refresh_interval_hours`, which catches what no
change list reports. A read
that failed is tried again after 10 minutes, so content hidden during a
Microsoft outage returns within about 15 minutes of the outage ending. Every
`sharepoint.access.reconcile_interval_hours` each library is also
reconciled: missed content changes and failed files are read again, and
files without a binding are looked up. While a walk saves a large library, the
update with which a change notification or scheduled read asks for a new read
of that library waits at most `sharepoint.access.drive_lock_wait_ms` for it and
is then skipped; the walk's own save
or a following scheduled read catches up later. This runs in either read model. Document content keeps arriving
exactly as before (the connection's change notifications start an
extraction) while the read model is `collection`.

When the read model is `document`, {{ brand }} also takes over the content
of every walked library and listens for permission changes: SharePoint's
change notification then reports content and permission changes, and
{{ brand }} applies both within minutes. A change of who may read a document
(a permission changed, or the document moved under other permissions) is
usually applied within a minute of the notification. A permission change on a
folder, a library or the site makes Microsoft forget {{ brand }}'s place in the
change list (see below); {{ brand }} then re-reads, first, only the
permissions on the path of the documents it serves, so the change arrives
within the notification time plus about (path sets × 5 ÷
`sharepoint.access.rate_limit_ru_per_minute`) minutes plus 10 seconds. The
connection's permission status shows the path sets of the last full refresh
and how long they took. A folder that newly stops inheriting is found either
by that refresh or by the background re-walk, whichever finishes first; when
the documents you serve sit in more than about 9,000 folders at the default
rate, the re-walk (about 45 minutes per million items) is the faster one, and
{{ brand }} then leaves those folders to the re-walk. For example, a library of
about a million items whose 330,000 served documents sit in 66,000 folders
gets a change on an already known permission root within the notification time
plus about 2 minutes, and a folder that newly stops inheriting within the
re-walk, about 45 minutes. This is the limit of read-only consent to
SharePoint.

When the app also has read access to the site through the SharePoint API,
{{ brand }} first reads SharePoint's own change log for that moment and
re-reads only the folders and documents it names, so such a change usually
arrives within a minute whatever the size of the library. It falls back to the
re-read and the re-walk described above for a change on the whole library or
site, for more than 120 changed items, or when the log cannot be read. Group
membership on the site is not in that log and keeps arriving through the
membership refresh. Every library is also re-walked once a day, which takes
about 45 minutes per million items in the background. A change of the content
itself (an edit, a new document, a document moved out of every scoped folder)
waits until `extraction.webhook_min_interval_s` (default 300 seconds) has
passed since the previous content read, so it arrives within that interval
plus about 15 seconds. The 5-minute check stays as the
backstop, so a lost notification, or a notification subscription that has
lapsed, delays a change by about 5 minutes instead of losing it. What the
switch starts is described under
[SharePoint read model](#sharepoint-read-model).

**How membership changes arrive.** In the `document` read model,
**Membership Change Tracking** reads Microsoft's list of directory changes
every 5 minutes for each connection: people added to or removed from an Entra
or Microsoft 365 group (as a member or an owner, also through a nested group),
deleted and restored groups, and disabled or deleted accounts. Microsoft
also notifies {{ brand }} of each such change, which starts that read at once.
Each person affected has their snapshot renewed 30 seconds after the read, so
a change takes effect within about 1–2 minutes, and within about 5.5 minutes
when a notification is lost. The notifications need the connection's webhook
secret and a public HTTPS address for the instance; without them only the
5-minute read runs. {{ brand }} creates and renews them by itself and removes
them when the `document` read model is switched off or the connection is
deleted. The *Document permissions* panel and `agnes admin sharepoint access
status <connection-id>` show it as *live* with the time of the last read and
until when change notifications are set up, *delayed* when a read has not
finished for 5 minutes, or *off* with the permission the app lacks. It is off
when the app has no `GroupMember.Read.All`; it turns live by itself within an
hour of the consent being granted, or at once when you run the consent check
afterwards. When it is delayed, {{ brand }} renews every linked person's
snapshot once, so a missed change still takes effect. While it is delayed or
off every admin gets one notification, *Membership Change Tracking needs
attention*, which goes away by itself once it is live again. When it is off,
and in the `collection` read model, a group change reaches {{ brand }} only
when that person's snapshot is renewed: after at most
`membership_refresh_interval_hours` plus about 15 minutes, which is about 2
hours 15 minutes at the default settings. A grant and a removal take the same
time. A change of a SharePoint site group's
members arrives within about two minutes when the library has change
notifications, and within about 15 minutes otherwise.

**Refreshing memberships now.** To apply a group change at once, renew the
snapshot by hand. For one person, run `agnes admin sharepoint access
membership-refresh --user <user-id>`; for everyone the connection reads,
*Refresh memberships now* in the connection's *Document permissions* panel or
`agnes admin sharepoint access membership-refresh <connection-id>`, which also
re-reads all site groups. People refreshed by hand go before everyone whose
snapshot is only due on schedule, and the refresh does not wait for a running
permission walk: in the `document` read model a tenth of
`sharepoint.access.rate_limit_ru_per_minute` is kept for membership refreshes,
so the person reads by their current groups within seconds.
People can also refresh their own snapshot, once a minute, with *Refresh my
access* on Settings › Access (`/settings/access`) or `agnes auth
sharepoint-refresh`.
To also cut sign-in and existing tokens at once, deactivate them in
{{ brand }} (`agnes admin deactivate <email>`).

**When Microsoft forgets the position.** If Microsoft answers that
{{ brand }}'s place in a library's change list is gone (for example after a
change to the library's own settings), {{ brand }} re-reads the permissions
of every ACL Set it knows right away and starts a permission re-walk of the
library in the background. Content changes keep arriving while the re-walk
runs; a permission change that only the re-walk can find waits for it, so for
a large library it can take as long as the first walk.

**When Microsoft cannot reach the instance.** Change notifications need
Microsoft to reach the instance's public address. An instance Microsoft
cannot reach (for example one on a private network) gets no notifications and
runs on the 5-minute check; its permission changes arrive within 5 minutes.

**Refreshing by hand.** *Refresh permissions now* on the connection's card
re-reads the permissions of every ACL Set of every walked library at once
(`agnes admin sharepoint access acl-refresh <connection>`). *Document
permissions* also shows, per walked library, the change generation
requested and applied, when permissions and content were last read, the
time since which a permission read has been failing, and the last reconcile.

**Settings** (under Privacy in [Instance settings](/admin/server-config)):
`sharepoint.access.rate_limit_ru_per_minute` (default 1,000) caps how much
of the tenant's Microsoft Graph budget {{ brand }} uses per minute, and is
lowered automatically for a while after Microsoft answers "too many
requests" — across every process only when the instance runs Redis
coordination, otherwise per process; `refresh_interval_hours` (default 2)
is how often the permissions of the known ACL Sets are renewed;
`membership_refresh_interval_hours` (default 2) is how often each person's
membership snapshot is renewed on schedule; `reconcile_interval_hours`
(default 3) is how often a full reconcile runs; `max_age_hours` (default 24)
is how old permission data may be before it counts as stale. A save is
refused when `refresh_interval_hours` or
`membership_refresh_interval_hours`, plus 20 % jitter and the 5-minute check,
is not less than `max_age_hours`.

**Relinking a Microsoft identity.** A person's account is linked to one
Microsoft identity at their first SSO sign-in. A sign-in to the same account
from another Entra tenant is refused with `sso_identity_conflict`, and so is
a sign-in from another person whose e-mail address was reused. When the
change is intended, run `agnes admin relink-identity <email>`: it removes the
link and the person's membership snapshot, and their next sign-in links the
new identity. If you move the instance's SSO sign-in to another Entra
tenant, every person who signed in before is refused until you relink them.
With super admin mode on, only a super admin can relink an identity.

## Keeping labelled files out

If your organization marks files with Microsoft Purview sensitivity labels,
{{ brand }} can leave the files carrying chosen labels out of its index. The
crawl reads the label of each new or changed file before it downloads it. With
`enforce`, a file with an excluded label is never stored, a copy {{ brand }}
already holds is removed, and a file whose label could not be read is not stored
until it is read: the crawl holds it back and tries again on its next run. The
filter needs the Postgres app-state backend and is off until you turn it on.

Set it on the [Server config page](/admin/server-config), in the `sharepoint.label_filter` section:

- `mode`: `off` reads nothing. `audit` reads labels and records what would be
  skipped, but skips nothing. `enforce` skips and removes.
- `excluded_label_ids`: the label ids (GUIDs) that keep a file out. Your
  Purview admin can give you the ids.
- `connection_ids`: the connections the filter covers. Empty covers all of
  them; name one to pilot there first.
- `max_reads_per_run`: the most label reads one crawl run makes in `audit`
  mode. Each read is one Microsoft Graph call, so use it to bound a pilot. `0`
  is unlimited. `enforce` takes no cap, because a file left unread would be
  stored.
- `on_unreadable`: what to do with a file whose label cannot be read because
  it is encrypted. `keep` crawls it as before, `skip` leaves it out.

Start with `audit` on one connection and read the overview before you switch
to `enforce`. The overview counts files by what the label read returned,
by label and by library, lists the files whose label changed, and shows
whether a label change also changed the file's change tag. It lists item ids
and label ids only, never file names or paths.

A file that is already stored and gains a label is only noticed when the file
changes or when you ask for everything to be processed again, because
SharePoint reports only changed files. Turning the filter on, or adding a label
to the list, does not sweep files that are already stored. A file the crawl skips
for an earlier reason, such as one over the size cap or of an unsupported type,
is never read for its label.

## From the command line (technical)

Find a connection's ID with `agnes admin connection list --source-type
sharepoint`.

```bash
agnes admin connection add --source-type sharepoint --name <name>  # a connection before IT sends the IDs
agnes admin sharepoint certificate generate <connection-id>  # make the key pair on the server, write only the .cer
agnes admin sharepoint certificate download <connection-id>  # write the current .cer again
agnes admin sharepoint extract <connection-id>               # run a crawl now
agnes admin sharepoint scope list <connection-id>            # the confirmed scopes and their filters
agnes admin sharepoint completeness <connection-id>          # documents in SharePoint vs indexed, per scope
agnes admin sharepoint breakdown <connection-id>             # what is missing, by file type and reason
agnes admin sharepoint access consent-check <connection-id>  # the Microsoft permissions the Document read model needs
agnes admin sharepoint access walk <connection-id>           # start a permission walk
agnes admin sharepoint scope load <connection-id> <scope-id> # first load of a scope on a library never walked
agnes admin sharepoint access status <connection-id>         # permission state and readiness per library
agnes collections reindex-folder <collection> <folder or link> --wait   # bring one folder up to date
agnes admin sharepoint labels summary <connection-id>        # what the sensitivity-label reads found
agnes admin sharepoint labels items <connection-id> --outcome unreadable_encrypted   # the files behind a count
agnes admin sharepoint labels probe <connection-id> <drive-id> <item-id>   # read one file's labels now, store nothing
```
