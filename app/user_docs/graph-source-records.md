---
title: "Admin guide: artifacts and tables as graph evidence"
summary: What the setting for Source Records does to the knowledge graph, who can see a claim that cites an artifact or a table, and when it stays off.
section: For admins
order: 16
requires: graph_source_anchors
audience: admin
---

A claim in the knowledge graph normally cites a document. A Source Record is
something else a claim can cite: so far, an artifact or a table.

Nothing in this version creates these claims yet, so turning the setting on
changes nothing you can see today. It prepares the permission rule they will
use.

## Who can see a claim that cites a Source Record

Each time someone reads the graph, {{ brand }} asks whether that person may open
the artifact or the table the claim cites.

- **Removing someone's access works at once.** Unsharing or trashing an artifact
  hides its claims straight away. Sharing it again brings them back.
- **The name follows the same rule.** A person who cannot open the artifact does
  not see the name it gave an entity.
- **Admins follow it too.** With super admin mode on, an admin does not read claims
  from someone else's private artifact.
- **Table access stops at the table.** A claim needs access to the table it cites.
  Row-level policies do not apply to the graph.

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
