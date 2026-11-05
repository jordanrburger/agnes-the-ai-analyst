---
title: "Admin guide: artifacts, tables and metrics as graph evidence"
summary: What the settings for Source Records do to the knowledge graph, who can see a claim that cites an artifact, a table or a metric, and when they stay off.
section: For admins
order: 16
requires: graph_source_anchors
audience: admin
---

A claim in the knowledge graph normally cites a document. A Source Record is
something else a claim can cite: so far, an artifact, a table or a metric.

Two settings under **Node graph** in [Server configuration](/admin/server-config)
control this:

- **Use artifacts and tables as graph evidence** turns on the permission rule these
  claims use.
- **Fill the graph from tables, metrics and artifacts** turns on the sweep that
  writes them. It needs the first setting on too.

## What the sweep records

Once an hour, with no model call and no cost in tokens, {{ brand }} compares your
tables, metrics and artifacts with what the graph holds, writes what changed and
removes what has gone. People can then ask what depends on a table or a metric:

- an artifact **uses** a table, or a metric, when the live data of its current version
  queries it
- a metric is **computed from** the tables it names

Only names enter the graph: a table's name, a metric's display name and an artifact's
title. Table rows, column values and descriptions do not, and neither do {{ brand }}'s own
internal usage tables. An artifact with no live data has no links, and one whose title
starts with punctuation or is a single character is left out.

To run the sweep now, use `agnes admin graph records reconcile`. If a run would remove
more than a quarter of a kind's records, it stops and tells you, in case a source failed
to load. Check the source. If the removal is real, rerun it with
`--kind <kind> --allow-large-delete`. This command only works from your own CLI or
browser session, not from a chat or an MCP connector.

## How a citation opens

A claim that cites a Source Record links to that object's own page: the artifact, the
table in the catalog or the metric. The page applies its own access rule when opened. A
metric has a page only where the metric catalog is on; elsewhere the citation names it
without a link.

## Who can see a claim that cites a Source Record

Each time someone reads the graph, {{ brand }} asks whether that person may open
the artifact, the table or the metric the claim cites. A metric needs access to every
table it names, as it does in the metric catalog, so a metric that names no table is
visible to everyone.

- **Removing someone's access works at once.** Unsharing or trashing an artifact
  hides its claims straight away. Sharing it again brings them back.
- **The name follows the same rule.** A person who cannot open the artifact does
  not see the name it gave an entity.
- **Admins follow it too.** With super admin mode on, an admin does not read claims
  from someone else's private artifact.
- **Table access stops at the table.** A claim needs access to the table it cites.
  Row-level policies do not apply to the graph, which is why only a table's name is
  stored.
- **A link can outlast your view of its other end.** Someone who can open an artifact
  but not the table it uses sees that it uses a table, without the table's name.

An admin's *revealed* correction on an entity still shows that entity to everyone,
with its attributes. It never shows the name of a source the reader cannot open,
or the quote: the entity appears under a name only if the reader can open a source
that gave it one. That holds only while the setting is on: with it off, these
claims stay hidden even on a revealed entity.

An admin can correct an entity only if they can read its evidence. With super
admin mode on, an admin who cannot open the artifact gets "not found".

## When it stays off

- **While SharePoint permissions are read per document.** Reads on these claims
  take too long in that mode, so the setting has no effect there, and
  [Server configuration](/admin/server-config) says so.
- **If you turn it off later.** Claims already written stay stored but are hidden
  from everyone, admins included, until it is on again.
- **Turning off the sweep** stops new writes. What it already wrote stays, and follows
  the first setting.
