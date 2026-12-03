---
title: "Admin guide: artifacts, tables, metrics, skills, memory and organisations as graph evidence"
summary: What the settings for Source Records do to the knowledge graph, who can see a claim that cites one, and when they stay off.
section: For admins
order: 16
requires: graph_source_anchors
audience: admin
---

A claim in the knowledge graph normally cites a document. A Source Record is
something else a claim can cite: so far, an artifact, a table, a metric, a skill, an
organisational memory item or a row of an entity list.

Five settings under **Knowledge Graph** in [Server configuration](/admin/server-config)
control this. A new instance created from the instance module starts with all of
them on except **Add skills and organisational memory to the graph**:

- **Use artifacts and tables as graph evidence** turns on the permission rule these
  claims use.
- **Fill the graph from tables, metrics and artifacts** turns on the sweep that
  writes them. It needs the first setting on too.
- **Add skills and organisational memory to the graph** adds those two to the sweep. It
  needs the other two on too.
- **Add organisations from an entity list** adds organisations from a table you name. It needs
  the first two on too. See [Organisations from an entity list](#organisations-from-an-entity-list).
- **Say which dependents the graph doesn't record** makes an answer about what relates to a table or a
  metric also say that data apps, and pipelines that run outside {{ brand }}, aren't recorded, so whether
  any of them depends on it is unknown. Without it, an agent can read their absence as "nothing depends on
  it". It changes only what answers say, not what the sweep writes.

## What the sweep records

Once an hour, with no model call and no cost in tokens, {{ brand }} compares your
tables, metrics and artifacts with what the graph holds, writes what changed and
removes what has gone. People can then ask what depends on a table or a metric:

- an artifact **uses** a table, or a metric, when the live data of its current version
  queries it
- a metric is **computed from** the tables it names
- a skill or an organisational memory item **mentions** a table or a metric that it names

Name matching is exact and needs no model. A distinctive name, such as `gold_orders`, counts
wherever it appears. A name that is also an ordinary word, such as `order`, counts only when
written as code (`` `order` `` or `order.total_amount`), or when a memory item lists it among its
entities, so a skill saying "in this order" is not linked to your `order` table. A skill that
uses such a name only in plain prose is not linked. {{ brand }} reads a skill's `SKILL.md`, not
its other files, and a `SKILL.md` over 1 MB is not searched: it keeps what it had, and the sweep
reports it as an error.

Only names enter the graph: a table's name, a metric's display name, an artifact's title
and a skill's name. A memory item also adds its statement, which its readers already
receive. Table rows, column values and descriptions do not enter, and neither do {{ brand }}'s
own internal usage tables. An artifact with no live data has no links, and anything whose name is a
single character or has no letter or digit is left out.

Personal memory and chats never enter. A memory item enters at the next sweep after it becomes
active, and retiring it hides its claims at once.

To run the sweep now, use `agnes admin graph records reconcile`. If a run would remove
more than a quarter of a kind's records, it stops and tells you, in case a source failed
to load. Check the source. If the removal is real, rerun it with
`--kind <kind> --allow-large-delete`. This command only works from your own CLI or
browser session, not from a chat or an MCP connector.

## Organisations from an entity list

An organisation, such as a customer, a vendor or a partner, is one entity across every source. {{ brand }}
learns which organisations exist only from a list you name, so it never guesses that two companies with
similar names are one.

Pick a registered table that holds one row per organisation, such as your CRM's accounts table, and set
**Entity list table**, **Entity list id column** and **Entity list name column**. The table can't be one of
{{ brand }}'s internal tables or carry an access policy, and saving refuses one that does.

- **Each row is one organisation**, kept apart by its id. Two rows with the same name are two
  organisations.
- **Only the id and the name are read.** No other column enters the graph, and the id is never shown to
  anyone.
- **A skill or an organisational memory item is linked** to an organisation when it names exactly one row.
  The name has to be written whole and capitalised as on the list. A one-word name counts only with its legal
  form, as in "Quillfeather, Inc." or "Quillfeather a.s.", or written with an inner capital, as in "TessaLoop", so a skill that says "heron
  sightings" is not linked to an account called Heron. A memory item's listed entities count however they're
  written.
- **A name that matches two or more rows links to neither.** "Acme Ltd" and "Acme Inc" have the same name
  once their legal forms are dropped, so a mention of either is left unlinked. Leaving it unlinked gives an
  incomplete answer. A wrong link would give one that's wrong.
- **To fix a link, correct the row.** The next sweep links mentions again from the corrected list.

Run `agnes admin graph organisations review` to see what the list couldn't settle. It writes nothing. It answers
for you, so you need read access to the list table, and it shows only the names, skills and memory items you
may read:

- names that match several rows, with the skills and memory items that mention them
- organisations from documents whose name isn't on the list
- organisations from documents that match exactly one row, as proposed merges. `--plan-out plan.json`
  writes them as a plan to review and apply with `agnes admin graph merge --plan plan.json`. Each entry is
  marked `"disjoint": true`, because a list row's evidence always sits apart from a document's, and carries
  `"allow_disjoint": false`. As for any merge across collections, set `allow_disjoint` to `true` on each
  merge only after you've checked that the document really is about that organisation; until then the merge
  is refused. The sweep never merges these itself.

A merge can take a document's organisation into a list row, but never merges a list row away, because each
row stays its own Organisation. If two rows are the same organisation, correct the list.

**Who sees them.** Someone sees the list's organisations only if they may read the list table, and then
they see all of them. Someone who may read a memory item that mentions an organisation, but not the list,
sees that it mentions one, without its name. While the table carries an access policy, nobody sees any of
them, admins included. Attaching a policy later hides them at once, and the next sweep removes them.

## How a citation opens

A claim that cites a Source Record links to that object's own page: the artifact, the
table in the catalog, the metric, the skill in the marketplace or the list of memory items you
receive. An organisation's claim opens the entity list table in the catalog, never one row. The page applies its own access rule when opened. A
metric has a page only where the metric catalog is on; elsewhere the citation names it
without a link.

## Who can see a claim that cites a Source Record

Each time someone reads the graph, {{ brand }} asks whether that person may open
the artifact, the table, the metric, the skill or the memory item the claim cites. A metric needs
access to every table it names, as it does in the metric catalog, so a metric that names no table is
visible to everyone. A plugin's skill needs a grant on the plugin, and a Store skill needs what the
Store listing needs. A memory item needs what delivery needs, so someone who dismissed an item stops
seeing its claims.

- **Removing someone's access works at once.** Unsharing or trashing an artifact
  hides its claims straight away. Sharing it again brings them back.
- **The name follows the same rule.** A person who cannot open the artifact does
  not see the name it gave an entity.
- **Admins follow it too.** With super admin mode on, an admin does not read claims
  from someone else's private artifact. An admin reads a plugin's skill only with a grant
  on the plugin, like anyone else.
- **Table access stops at the table.** A claim needs access to the table it cites.
  Row-level policies do not apply to the graph, which is why only a table's name is
  stored.
- **A link can outlast your view of its other end.** Someone who can open an artifact
  or a skill but not a table it names sees that there is a link to a table, without the
  table's name. A memory item's own text still shows what it says, as it does wherever
  that person receives the item.

An admin's *revealed* correction on an entity still shows that entity to everyone,
with its attributes. It never shows the name of a source the reader cannot open,
or the quote: the entity appears under a name only if the reader can open a source
that gave it one. That holds only while the setting is on: with it off, these
claims stay hidden even on a revealed entity.

An admin can correct an entity only if they can read its evidence. With super
admin mode on, an admin who cannot open the artifact gets "not found".

## When it stays off

- **While SharePoint permissions are read per document**, unless **Use artifacts and
  tables as graph evidence with per-document permissions** is on too. Until then the
  setting has no effect there, and [Server configuration](/admin/server-config) says
  so. With both on, each read still asks the source's own rule. For people who can
  open almost every document, a search for one record type and the relationship
  counts on the Knowledge Map can be slow there.
- **If you turn it off later.** Claims already written stay stored but are hidden
  from everyone, admins included, until it is on again.
- **Turning off skills and memory** skips them in the sweep and hides what it wrote from
  everyone, admins included. Admins stay on the slower reads described below until you run
  `agnes admin graph records remove --kind skill` and `--kind memory`. Those commands refuse
  while the setting is on, and turning it on again writes the records back with no model call.

## What skills and memory change for admins

An admin has no automatic access to skills and memory, so once any such record exists, graph reads
check those claims one by one. Evidence from documents still uses the maintained totals for an
admin whose access reaches all collections at once: an admin on a full credential, or a super admin
while super admin mode is on:

- Library collection counts, the type map, facets and collection summaries stay quick. An entity whose
  only evidence is a skill or memory item the admin can't read is left out of them.
- With the graph visibility mode set to all evidence, these reads check every claim and get slower.
  On a graph of millions of claims they can pass the time limit, so leave this off there for now.
- An admin on a narrowed credential, an ordinary admin while super admin mode is on, and anyone
  granted collections one by one don't get those totals, so these reads stay as slow for them as they
  already were.
- An admin can correct an entity only if they can read some of its own evidence. One known only from a
  skill or memory item they can't read answers "not found", as an unknown entity does; getting access
  to that skill or item is how to correct it.
- The corrections list shows the entities an admin can read, with only the names that come from
  evidence they can read. A correction on an entity that no longer exists is left out.
- Ingest reports stay whole for document collections.
- SharePoint connections show their graph counts, except with the visibility mode set to all evidence.
- An admin on a narrowed credential, or an ordinary admin while super admin mode is on, sees corrections
  without names and SharePoint counts as unavailable, as before.
- **Turning off the sweep** stops new writes. What it already wrote stays, and follows
  the first setting.
