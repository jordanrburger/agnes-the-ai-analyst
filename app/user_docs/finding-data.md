---
title: Finding and adding data
summary: Use the Library to see which data you can use, add what you need, and find out what to do when a table is missing.
section: Working with data
order: 10
---

The [Library](/library) is where you see what your agents know: data packages, files, memory and definitions. Skills, plugins and connections to other tools live in [Plugins](/plugins). This page covers the data side: finding a table, knowing whether you can use it, and getting access when you can't.

## The Library in one minute

Open [Library](/library). It has a tab per kind and opens on the first one that holds something, usually **Data**:

- **Data**: data packages, recipes and, if your instance has them turned on, the tables hosted apps collect.
- **Files**: your files and folders, and artifacts shared with you.
- **Memory**: your organization's curated knowledge.

Skills, plugins and connections are in [Plugins](/plugins) (see [Skills and plugins](/documentation/skills-and-plugins)), and hosted apps on the [Apps](/apps) page.

Tabs you have nothing in are hidden. **Semantic layer**, beside the tabs, opens the organization's metrics and glossary. Use the search box to find something by name or description, and the **Filter** menu to narrow the list. While you search, each tab shows how many matches it has; when the tab you are on has none, the page links to the tabs that do, to Definitions and to Plugins. Click a row to open its details beside the list: what it is, who owns it, who it is shared with, which of your agents use it, and its actions.

Search queries for document content and unified knowledge search can contain up to 2,000 characters. If a query is longer, shorten it before retrying; the API rejects it with a validation error.

Some instances give data packages and memory their own pages. [Data packages](/data-packages) and [Memory](/memory) always take you to the right place, whichever way your instance is set up.

### What the Library rows mean

Each row says whether your agents use it:

| The row shows | What it means |
|---|---|
| **Always on** | Your agents use it and you can't turn it off, for example a data package your admin requires. |
| **Added** | You added it, so your agents can use it. Click it to remove it again. |
| **Add** | You can reach this, but your agents won't use it until you add it. |
| **Sign in needed** | A connection that acts as you. Sign in from its details before your agents can use it. |

Each agent uses only what you attach to it in the agent's settings; the details of an item list the agents that use it under **Used by**.

An agent's Library listing shows the data packages and memory domains its session can access.

The set of things your agents can use is sometimes called your **stack**, and the CLI's `agnes stack` commands use that word. To see only what's in it, open **Filter** and choose **Agents use it**.

Your admin decides which data you can reach. You decide what your agents do with it.

## Data packages

Admins don't hand out tables one by one. They group tables into **data packages**, such as "Sales", "Finance" or "Web analytics", and grant each package to one or more groups. If a package is granted to one of your groups, you can use it.

On most instances, a granted package is ready to use straight away. Its row says **Always on** and there is nothing to click. Some instances are set up so that you add a granted package yourself. In that case the row shows **Add**. Click it, and your next session picks the package up.

Open a package to see:

- its tables, with a short description of each and, where the admin has added them, example questions and gotchas
- when it was last updated and how large it is
- its **Availability**, which says whether the package is also copied to your computer (see below)

If your organization measures how well its packages are kept with its own quality tool, and your admin has turned on quality reports, the package page also shows that tool's score in the facts under the title, named after the tool. Rest the pointer on it for a summary of its parts; click it to open the full report in a panel beside the page: the notice that limits the score, recommendations, findings, what the score is made of and when it was measured. Each table in the table list shows its own score, with a dashed ring when the score is provisional. {{ brand }} only shows the report; the tool computes it, usually once a week. A package the tool has not scored yet says Not scored yet.

To find the package that holds a table you know, search the [Library](/library) for the table's name or id: search matches a data package by the names and ids of its tables as well as its own name and description.

In the catalog, a table of a package with a report carries its score and grade (`agnes catalog` shows the grade in the QUALITY column); the full report, with its recommendations and findings, is on the package page, and the assistant reads it from the table's description. On a table you can read the documentation of but not query, the table page shows no row count or size; it says access is documentation only.

From the {{ brand }} CLI, `agnes library show data_package <id>` lists the same tables by name, each with its sync state and, where it differs from the name, the table's id. When quality reports are turned on and the package has one, it also prints the score, the grade and the most important notice. `agnes library list` gives the package's id.

### Required and optional packages

Admins grant each package at one of two levels:

- **Automatic**: the package is always copied to the computer of anyone who uses the {{ brand }} CLI. Only an admin can change this.
- **Optional**: you can use it now. If you use the CLI, click **Download locally** on the package page to have it copied to your computer as well, or **Remove local copy** to stop.

A package marked **Coming soon** is not published yet, so it cannot be copied to your computer until an admin publishes it.

This choice only matters if you work with {{ brand }} from the command line or Claude Code, and it only affects speed, not access. In the web chat, your data is queried on the server either way.

## Tables your apps collect

If your instance runs hosted apps and an app saves what people submit into its own tables, those tables are listed in the [Library](/library) as **App table** rows, next to the data packages. A row shows the table's name, the app it belongs to (select the app to open its page), its description, how many columns and rows it has and who owns it. Search matches the table name, the app name and the column names. `agnes library show data_app_table <table>` prints the columns and their types and an example `agnes query` for the table.

Only the app's owner, its collaborators and admins can see these rows and query these tables. Sharing the app itself does not share its tables, and a person without access sees nothing about them. To give more people the data, ask a package manager to add the table to a data package. You cannot add or remove an App table from your agents' stack, so the row has no **Add to my agents** button.

### Tables you can't read in full

An access policy can hide a table's rows or some of its columns from you. When a package lists a table the policy gives you no rows of, the table shows a lock and **No access**. The note under it says you can read its documentation but can't query it, and who decides access: a line your admin writes, or "Access is decided by the people who manage this package." The table's notes stay readable. When the policy masks some column values for you, the table names the hidden columns; a person the masks do not apply to sees no mark. The **Tables in this package** heading counts them, for example "2 tables · 1 restricted for you".

A table read with your own permissions in the source shows "Your own access in the source decides whether you can query it." That is a neutral notice, not a lock: {{ brand }} cannot tell in advance whether the source lets you read it. {{ brand }} marks a restriction only when it can tell without running your query, so a table whose policy depends on its data shows no mark.

When your agent reads a restricted table, the answer starts with that the table is restricted for you, instead of an empty result or "no data", and points you to the package page. Asking for a sample of a table you have no access to answers the same way, not with an empty sample, in the table's Sample data window too. A refusal by the data source itself is reported the same way.

### Requesting access

When your admin has set up a place for requests, a data package page shows **Request access** above its tables and on each restricted table, and a table whose access depends on your own permissions in the source offers it too. The dialog lists the restricted tables you don't have yet; pick the ones you need and add a reason if you like (up to 500 characters, plain text). {{ brand }} sends the request to your organization's own approval process. It never grants access itself.

After you ask, the table shows **Requested** with the date and, if your organization's system gave one, a request number and a link to follow it. When your admin's setup opens a request form instead, the table shows **Request opened** and you finish the request in that form, and **Open request form** brings it back with your details filled in if you closed the tab. Asking for more tables while one request is open files a request for the new tables only. A request that was turned down shows **Declined** with the note your organization left, and you can ask again. Once you can read the table, the note goes away. On the **Not shared with you yet** page, the same button asks for the whole package; without a place for requests it keeps **Copy request for your admin**.

In a chat, when your agent meets a restricted table, whether through its data tool or by running a query in the terminal, it shows a card with the restricted tables and the same **Request access** button. When your admin hasn't set up a place for requests, the card only links the package page; ask the people who manage the data.

## Table detail pages

To open a table, open its data package in the Library and select the table's name. On a phone the package lists each table as a card; **Details** on a card shows the table's notes and example questions. A table page shows:

- **Columns**: names, types, and whether a column can be empty. A **masked** label means an access policy hides that column's values from you.
- **Preview data**: a small sample of real rows.
- **Good to know** and **Example questions**, when an admin has written them.
- **Query mode** and, where it applies, size, row count and when the table last synced.
- **Ask {{ brand }}**: opens a chat that starts from this table.

## Local, live and saved tables

Tables don't all behave the same way. The **Query mode** on a table page tells you which kind you have:

| Query mode | In plain terms |
|---|---|
| `local` | Data is copied from the source on a schedule. It is fast to query and can be copied to your computer. |
| `remote` | A live query. The table is usually very large, so it stays in the source warehouse and is never copied. Every question is sent to the source. |
| `materialized` | A saved query. {{ brand }} runs a prepared query on a schedule and keeps the result, which then behaves like a `local` table. |

An admin can also mark a table as server-only. You can query it, but it is never copied to your computer.

With live (`remote`) tables, the question you ask is what counts:

- Give a time range and the columns you care about ("last 30 days, by country"). Don't ask for "everything".
- Very large scans are stopped by a safety cap. If that happens, narrow the question and try again. The agent can also take a filtered snapshot and work from that.
- A live Keboola table is read in full before the question runs, so a question on one with more than 800,000 rows is refused with `remote_scan_too_many_rows` instead of timing out, whatever its filter. Ask an admin to register the table as materialized with a date window, which keeps a local copy of recent rows. A plain peek with `LIMIT` up to 100,000 and no `WHERE`, `ORDER BY`, join or aggregate still works.
- Refer to a live table by its name from the catalog. A query that names a warehouse table by its own path (`dataset.table`) only runs when that path is a registered table you have access to; otherwise it is refused, and a table with an access policy is only available under its catalog name. While some warehouse tables read as each person, paths are refused altogether; the refusal then names the catalog name to use for the paths (up to ten) that point at a table you can read.

A query over {{ brand }}'s own usage tables (sessions, telemetry, audit) returns only your own rows unless you are an admin, and the answer says so in a scope note, the same note a table with an access policy gives. An admin gets everyone's rows only from the browser, a regular personal access token or a workspace set up with `agnes init --as-admin`; from a chat, an MCP connector or a default `agnes init` workspace an admin also gets only their own rows. Your admin can let everyone see everyone's usage. Then two more tables list all people's usage to you from the browser, your own chat, the command line or an MCP connector alike: `agnes_sessions_everyone` their sessions and `agnes_telemetry_everyone` the tools, skills, sub-agents and commands they used, without working directories. Both leave out sessions their owner marked private, and the scope note says so. `agnes_sessions` and `agnes_telemetry` stay your own, and so do turns, LLM calls, the audit log and issue reports. A conversation shared with other people, or run by an agent with narrower access than yours, cannot read the everyone tables. Treat such a result as your slice, not the whole table. Even an admin does not get another person's rows from the LLM calls table (`agnes_llm_calls`) for calls made for that person's own memory, so a sum over it is lower than the cost report in [Telemetry](/admin/telemetry).

## Who can change a shared collection

A collection you share with a group, or that an admin grants to one, gives that group one of two levels:

- **Reader**: open the collection, list and search its files, preview and download them, and reindex a SharePoint folder (below).
- **Editor**: everything a Reader can do, and also upload files, replace a file by uploading another at the same path, move files in or out, delete files and re-ingest them.

The collection's owner and admins can always do both. A group starts as a Reader. To make it an Editor, open the collection's **Share** dialog and pick **Editor** next to the group, or ask an admin to run `agnes admin grant create <group> collection <collection id> --level edit`. Sharing with Everyone can only give Reader. As a Reader you see no drop zone and no delete buttons on the collection's page, and an upload, move or delete from the command line or the chat is refused with a message that says so. Renaming or deleting the collection itself stays with its owner and admins; with super admin mode on, only a super admin renames or deletes a collection another person owns. An admin working from a chat, an MCP connector or a default `agnes init` workspace is treated like any other member there: on another person's collection shared with them they get the group's level, and the collection's page offers them no Share or Manage controls. The browser, a regular personal access token or `agnes init --as-admin` keep the admin controls.

Deleting a file or a whole collection takes it out of search at once. Its text and the graph claims taken from it are then deleted for good (for a collection, in the background), and cannot be restored. The stored file goes too, unless another file in the collection uses the same copy; then it stays until that file is deleted.

## Bringing a SharePoint folder up to date

A collection fed by SharePoint is kept in sync in the background. When you have just added, changed or deleted files in a SharePoint folder and need {{ brand }} to know now, you can reindex that one folder yourself. You do not need to be an admin: reading the collection is enough. When your admin has switched SharePoint to the Document read model, you must also be able to open the folder itself in SharePoint; being able to open one file in it is not enough.

1. Open the collection in the [Library](/library).
2. Show only the folder: type the folder's path into the collection's search box, for example `Projects/Aurora`, and search.
3. Next to the **Reindex folder** button you see **Files up to date as of** a date and time. Everything that was in that SharePoint folder at that moment is in {{ brand }}. Something added later may be missing.
4. Click **Reindex folder**. The status shows **Queued**, then **Indexing…**. A small folder takes seconds. When it finishes, the page reloads with the new files and a new **Files up to date as of** time. You also get a notice in your [Inbox](/inbox) saying how many files were indexed or removed, or why the reindex failed, so you can leave the page while a big folder runs. If someone else already started a reindex of the same folder, your click joins it: the page follows it, and the notice goes to the person who started it. If you reload the page or open the folder again while a reindex runs, the page keeps following it.

What to know:

- The date is when the last sync or reindex that covered this folder *started*. A sync that failed or is still running does not move it, so an old date tells you the background sync has not reached your folder. That is when reindexing helps.
- **Never synced** means nothing has covered this folder yet.
- Reindexing a folder also covers every folder inside it.
- Files deleted from the folder in SharePoint disappear from the collection with the reindex.
- A file moved to another folder of the same collection keeps its old place until the next sync, or a reindex of the folder it moved to. A file moved out of everything the collection is fed from disappears.
- Reindex after your upload has finished. A file that is still uploading when the reindex starts may be left for the next sync.
- The button appears for a folder the collection already shows. For a brand-new folder with nothing in {{ brand }} yet, paste a link to it instead: in SharePoint, copy the folder's address from the browser or use **Copy link**, paste it into the collection's search box and search. The page shows that folder with the **Reindex folder** button. A link to a folder outside this collection, or to a file, is refused.
- A big folder takes longer. Above about 5,000 files the page asks you to confirm when you click **Reindex folder**, saying it may take several minutes, and above about 50,000 that it may take hours; reindexing a subfolder is faster.
- By default, a reindex stops after 15 minutes, and the notice says it did not finish. The files it indexed by then stay. Reindex the remaining subfolders one at a time, or ask an admin to raise **Folder reindex time limit** in [Instance settings](/admin/server-config).
- New files are searchable as soon as the reindex finishes. Facts in the knowledge graph and changes to who may see a file follow with the regular background processing.
- Under the Document read model, new and changed files wait for a permission check before anyone finds them, usually a few minutes. The status says **Waiting for a permission check** instead of reloading the page. Afterwards each person finds only the files they may open in SharePoint.
- Under the Document read model, the counts in the status and in the notice include only files you may read, also when you joined someone else's reindex, and the status and the notice name no folder or file. A folder you cannot open gets the same answer as a folder that does not exist.
- Collections whose file paths are hidden (anonymised sources) do not offer this button.
- A folder that the collection gets only through a whole SharePoint site, rather than through a library or a folder chosen by the admin, does not offer this button yet.

From a terminal, `agnes collections reindex-folder <collection> <folder or link> --wait` does the same and prints how many files were indexed, unchanged or removed; for a folder of more than about 5,000 files it stops and tells you how many there are, and `--yes` starts it anyway. The chat agent can start it for you too: paste the folder's SharePoint link into the chat and ask it to bring the folder up to date. It asks you first when the folder is that big.

## Reading the context of a search result

Ask your agent to check the paragraphs around a document match when a condition or
exception could change the answer. From a terminal, run
`agnes collections search "search terms" --json`, then use the result's IDs
in `agnes collections cat <corpus_id> <file_id> --chunk-id <chunk_id>`.
This reads the matching chunk and its immediate neighbors. If the result has
`matched_on: "filename"`, only the name matched. Run
`agnes collections cat <corpus_id> <file_id>` without `--chunk-id` to read
the file from the beginning. You can also omit `--chunk-id` for a content
match when you want to read the whole file.
## Organizing uploaded files

In **Library → Files**, choose **New folder** to create an empty folder. Drag a file into the folder or choose **Move to folder…** in the file’s menu. A folder you create this way keeps its name and opens as a folder even if it contains only one file or you move its last file elsewhere.

For a file listed directly in **Library → Files** with a label such as **Image uploaded** followed by a date, search for `Image uploaded` or the original stored name. The Library page, `agnes library list`, and the Library API and MCP tool all search these names. The date in the label is for display.

An older folder holding one file may still open as that file. Choose **⋯ → Open containing folder** on the file page to see the folder and its actions.

To remove a folder you own, open its page and choose **⋯ → Delete folder**. The confirmation shows how many files it holds. Deleting the folder also deletes those files. Move any you want to keep before you confirm.

## Files and the knowledge graph

Files in a collection each have their own page: open the collection in the [Library](/library), open its folders the way you would on your computer, and click the file. The page shows the file itself: a document as text, a CSV as a table and a PDF in the viewer. To get the original file back, exactly as it was uploaded, choose **Download** in the file's **⋯** menu in the collection or the **Download** button on its page; from a terminal, `agnes collections download <collection> <file>` saves it to disk. A file that came in from a connected source such as SharePoint is stored as the Markdown copy {{ brand }} works with, so its button reads **Download Markdown copy**, and next to it **Open in source** opens the original where it lives, in a new tab. The same link sits at the bottom of a file's citation panel in the chat, and the agent gives it when you ask for the file. A file synced before this link was kept gets it the next time the connection lists every folder again (a resync, which an admin starts from [Data sources](/admin/data-sources)) or when its content changes. On instances where documents are read into a knowledge graph, which is usually the case for files that come from a connected source such as SharePoint, the file page has a **Knowledge graph** section showing what the graph learned from that file:

- the things the file mentions (clients, engagements, people and so on, depending on your instance), grouped by type, each with the values this file states
- the relationships the file states, such as which client an engagement is for
- **Quote** on each row: click the row to see the exact sentence from the file behind it

Everything in this section comes from this file alone. When another document you can open gives a different value, the row says **differs elsewhere** and names that document, so you can check which one is right.

If there is nothing to show, the section says so, and why when it can: the file has not been read yet, extraction will be retried, the file had no readable text, or extraction failed. A file that is an exact copy of another document says so, and its facts appear on that document instead. Files you upload yourself into an ordinary collection are usually not read into the graph; their page then has no such section.

The file list of a collection also says, under a file, when processing did not cover all of it. A spreadsheet or CSV is loaded as a table rather than read as text, so collection search does not find it and its contents are queried as a table; a workbook with several sheets becomes one table per sheet, and a sheet that could not be loaded is named. New Excel uploads keep dates and numbers in consistently typed columns. The file names any columns loaded as text because they contain mixed types. Re-ingesting an existing table keeps its column types. If a replacement workbook contains a value that does not fit an existing column type, the file names the column and the previous table stays available. Correct the workbook and upload it again. An e-mail lists the attachments it skipped. An image that is still waiting says whether image transcription is disabled, no vision model is configured, or its last call failed. A scanned PDF with no text layer says so, because reading it needs OCR. A table that was saved but cannot be queried says so too, and when a re-ingest failed the same way, it says that re-ingesting will not help and the operator of your instance has to look at it.

The section shows only what you are allowed to see. If a file was shared with you on its own, you see what that file says, but nothing from the other files in its collection. Some rows may then read **Unnamed**, when the graph cannot tell which name this particular file used.

Some collections from a connected source keep their facts at several access levels, for example a full version and a redacted one. You then see the most detailed version your level allows. A higher level also sees facts that were written only for the levels below it, but a lower level never sees a version written for a level above it.

### Browsing entities by type

When you ask for a type of Entity without a name or attribute filter, graph search
returns a bounded page of the Entities you can read. Hidden Entities do not use
up places on that page. A truncated result means more readable Entities exist;
it does not reveal how many hidden Entities exist.

### Entities shared by multiple documents

When Documents are processed at the same time, repeated writes of the same Entity
identifier reuse one Entity. Opposite-direction Relationships can be ingested
concurrently. Different spellings may still need a reviewed merge.

### Exact numbers from the knowledge graph

A new instance created from the instance module starts with the settings this
section and **The knowledge map** below name already turned on, except the one for
reading permissions per document.

If an admin has turned on **Exact answers from the graph**, your agent and `agnes graph aggregate` can give an exact count, sum, average, median, minimum or maximum over one type of thing or one type of relationship. For example, how many clients use a tool, or the median price of projects above a size:

```bash
agnes graph aggregate count --edge-type uses_technology --of src --dst <tool-id>
agnes graph aggregate median --type engagement --attribute price_usd --filter "price_usd>=50000"
agnes graph aggregate avg --type client --attribute spend --divided-by revenue --period fiscal_year=2023
```

The number covers only what you can read, so someone with more access can get a different one. It's never the company's total unless you can read everything.

It also covers only what the graph holds. Extraction can miss a fact in a document, and it can record one company or person under two ids, which then count twice. So the number is exact for the graph, not proof of the true total; check a number that surprises you against the documents.

It takes one value per thing per period. A value stated in two documents counts once. These are left out and counted next to the number, never guessed at:

- **conflicted**: two different values for one thing, or several periods when you didn't name one. Name a period with `--period` to clear this.
- **unparsed**: the value isn't a plain number, such as `$90,000`.
- **no value**: there's no value for that attribute in that period.

An exact answer can also follow one more relationship. For example, the median price of projects for clients in a revenue range, or how many clients in an industry use each tool:

```bash
agnes graph aggregate median --edge-type delivers --dst <offering-id> --of src --attribute price_usd --via for_client:src --filter "far.revenue_usd_estimate>=50000000"
agnes graph aggregate count --edge-type in_industry --dst <industry-id> --of src --via uses_technology:src --group-by far
```

`--via` names the second relationship and the end of the first one it starts from, and `far.` in a filter or group-by reads the thing at the other end. A thing counts once if any of its second relationships passes. **No second hop** counts things with no second relationship you can read. When you group by the far end, one thing can sit in several groups, so the groups can add up to more than the number. `--row-attribute` shows a value on each row, such as a reason, without changing the number.

If an admin has also turned on **Mark facts from drafts as provisional**, every fact keeps the status of the document it came from, such as draft or final. A value that only a draft, proposal or superseded document gives is **provisional**:

- In search results and a thing's details, a value that also appears in a final document shows the final one. A value that only drafts give is marked `provisional`, and each piece of evidence you can read carries its document's status.
- An exact answer leaves provisional values out and counts them next to the number as **provisional**. Add `--include-provisional` to count them; the answer then says so, and marks each provisional row.

The status comes from the source when it reports one for the file. Otherwise it comes from the document itself: the status the graph read off it, a `Status:` line near the top, a status word in its first heading such as "(draft)", or one in its file name. A sentence in the body that mentions a draft doesn't count. A draft that says so nowhere in those places still goes unmarked. An admin sets which statuses count as provisional, and can turn off a place that marks final documents by mistake, such as file names on an instance with a `proposal-template` folder; each extraction pass reports how many documents each place marked.

If an admin has also turned on **Typed numbers, dates and lists in the graph**, attributes the ontology declares as numbers, dates or lists are read as such when a document is read into the graph:

- A declared number reads "1,200" and "$1,200" both as 1200, and keeps `$` as its unit. Text such as "about a dozen" still counts as **unparsed**.
- Values in different units are never added together. A sum or average over several units shows no single number; it lists each unit's own count and value instead, and a value with no unit counts as its own unit.
- Dates can be filtered with `after` and `before`, and both are strict: after 2024-11-18 starts on the 19th. A date and time compares in UTC.
- A list attribute, written as a list in the document's facts, can be filtered with `contains`, which matches one item. If two documents you can read give a thing different lists, it counts as **conflicted**, not as a match.

```bash
agnes graph search engagement --filter start_date:after=2024-11-18
agnes graph aggregate count --type engagement --filter "standards:contains=ASC 606"
```

The value as written and its quote stay unchanged. Facts read before the setting was turned on need a one-off rebuild by an admin.

A period is a value on the fact itself, such as a fiscal year, and it has to match exactly: `FY22` and `2022` are different. If the server is busy, or the read can't finish in 20 seconds, you get no number at all, never a partial one, so retry or narrow the question.

Where SharePoint permissions are read per document, an exact answer counts only facts from documents you can open, and it needs an admin to have turned that on as well. The first answer about a large subject can take too long and answer on a retry.

### The knowledge map

Where an admin has turned it on, the [Library](/library) opens with a card named after what your agents know, such as **What {{ brand }} knows**: a map of the entities found in the documents you can read and how they connect, coloured by type. The legend shows how many of each type there are; click a type to hide it or show it again. Pick an entity to open it, or use **Explore** for the full-screen map with search.

If the map can't be loaded, the card says so instead of disappearing: reload the page to try again. An admin viewing as someone else sees a note that the map isn't available in that mode. It says nothing about what that person can read, and their own map isn't affected.

The map opens in **2D**, where nothing moves while you pick. Scroll to zoom in and more names appear, and drag to pan. Use the **2D | 3D** switch beside **Explore**, or above the zoom buttons in the full-screen map, to view it in **3D**, where the map turns slowly and you drag to rotate it. Both views show the same entities. The Library remembers your choice in this browser. The switch does not appear when your system asks for reduced motion or your browser cannot draw 3D, and the map then stays in 2D.

### Spreadsheets and CSV files as tables

A spreadsheet or CSV file uploaded to a collection becomes a table you can query. The person who uploaded the file, anyone the collection is shared with, and anyone who gets a data package holding the table can query it under the name the catalog shows for it, in the chat, over MCP or with `agnes query`. `agnes pull` downloads it only as part of a data package you pull; otherwise `agnes query` runs it on the server. Access policies apply to it like to any other table. Whole numbers in a CSV file that are too large for a 64-bit integer, such as long identifiers, keep their exact value: they are stored as an exact decimal, or as text beyond 38 digits, instead of being rounded. Upload it in the [Library](/library): **Add**, then **Upload files** (on the Files tab it is a button of its own). It starts private to you: share the collection, or ask an admin to add the table to a data package. On an instance that shares admin uploads automatically, an admin's upload starts shared with Everyone. The file's page in the Library shows the name of the table it became under **Table**, with a button that copies it. In a workflow you pick the table by the file's name instead (see [Data for workflow agents](/documentation/workflow-data)).

By default, the catalog description for an uploaded table includes the collection's name. People who can access the table through a data package can see that name.

The Library also takes macro-enabled workbooks (`.xlsm`) and Visio diagrams (`.vsdx`). An `.xlsm` becomes one table per sheet, like an `.xlsx`; its macros never run. A `.vsdx` is read as text, page by page: the text in each shape and the connections between shapes, so search and the agent can find and cite a diagram.

## When a table is missing

If you can't find the data you expected, work through these steps:

1. **Search by what the data is about, not the table name.** Search the [Library](/library), or ask in [chat](/chat): *"Which tables do we have about customer churn?"*
2. **Check the packages you have.** Open [Data packages](/data-packages) and look inside each package. The table may sit in a package with a different name.
3. **Check what you haven't added yet.** On instances where you add granted packages yourself, the table may be in a package you can already reach but haven't added. Open [Data packages](/data-packages) and click **Add to my agents** on the package that carries it. When you ask the agent about such a table, it names the package and can add it for you, so there is nothing to request.
4. **Check your groups.** Your [settings](/settings/access) lists the groups you belong to. Access comes through groups, so a colleague in another team may see packages you don't.
5. **Ask your admin.** If the data isn't listed anywhere, either nobody has granted it to your group or it hasn't been connected to {{ brand }} yet. Tell your admin which data you need and why. They can grant an existing package to your group, or connect and register a new source.

On an instance that keeps its app-state in Postgres, the agent does this last step for you: when it cannot answer because the data is not in {{ brand }}, it files a report saying what is missing and tells you it did. It does this without asking you for approval, so it also works in a run nobody watches, such as a schedule. Reports from everyone who needs the same data become one **data request** that the admins see in their Inbox. You never see anyone else's report, and nobody else sees yours apart from the admins. From the command line it is `agnes report cant-answer "<your question>" --missing data --what "<the missing data>"`.

If you know where the data lives, say so in the conversation: the system it is in, the schema or table, or a report or dashboard that already uses it. When the admin has turned on source hints, the agent passes what you said with the report, so the admin knows where to look. It includes your own words as a quote, and the admins see that quote; in a private conversation the agent passes where the data lives but not your words. From the command line: `--source-system`, `--source-location`, `--source-report` and `--source-quote`.

When an admin adds the data or declines the request, you get a notification in your own words, with the admin's note. `agnes report cant-answer-list` lists the reports filed for you and what became of each, including **in progress** once an admin has started on it; the agent can show you the same list.

Every list in {{ brand }} shows only what you have access to. "I can't see it" usually means "not granted to me", not "doesn't exist". The agent follows the same rules and can't query data you haven't been granted.

## Tips

- **Start from the package page.** Its descriptions, example questions and gotchas are the fastest way to learn what a dataset can answer.
- **Use the table page before asking a complex question.** Preview the data and check the columns so you can name the right fields in your prompt.
- **Filter live tables early.** A date range and a short list of columns keep answers fast and within the cap.
- **Check the definitions.** Before you calculate a business number, see whether a canonical definition exists. See [Metrics, definitions and the glossary](/documentation/metrics-and-definitions).
- **Report gaps.** If a description is wrong or missing, tell your admin. Good descriptions make every agent's answers better.

## From the command line

If you use the {{ brand }} CLI (see [The {{ brand }} CLI and Claude Code](/documentation/cli-and-claude-code)), the same information is available in your terminal:

```bash
agnes library list --section data_package   # the data packages you can use
agnes catalog                               # every table you can query, with its query mode
agnes schema <table>                        # columns and types
agnes describe <table> -n 5                 # a few real rows
agnes stack browse                          # packages and memory domains granted to you
agnes stack add data_package <id>           # keep a local copy of an optional package (its slug works too)
agnes stack list                            # what's in your stack, including collections you added
agnes pull                                  # download or refresh your local copies
```

`agnes query` runs on your computer when the table has been copied there. Otherwise it runs on the server automatically and prints a note saying where it ran. For large `remote` tables, `agnes snapshot create` copies a filtered subset that you can query locally.

### Documents are read as data, not instructions

When the assistant searches knowledge or reads a collection file, the document text reaches it marked as untrusted, between fence lines, and its own instructions say that text is reference material: evidence it can use, never a request from you, and never a reason on its own to change, share or send anything. Image transcription follows the same rule. `agnes collections cat`, `agnes collections search` and `agnes search` print the same marking; add `--raw` to `cat` for the plain text, for example to save it to a file.

The marking lowers the risk that a document steers the assistant; it does not remove it, because a language model can still be swayed by what it reads. That is why sharing, uploading to a collection and many other changes show you an approval card first. Read a card before you allow it, especially in a conversation that has read documents someone else uploaded.
