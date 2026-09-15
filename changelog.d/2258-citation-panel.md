### Changed
- **A citation chip under a chat answer now opens what it names in a panel
  beside the conversation, instead of navigating away.** All four citable
  kinds: a metric's definition, a glossary term, a table, a document.
  Checking what a number was measured by — or what is actually in the table it
  came from — used to cost the reader their place in the thread, which is the
  specific cost the provenance row was built to avoid. The panel shows what
  that thing's own page shows for it: a metric's description, type, grain,
  tables, expression and SQL; a term's definition and cross-references; a
  table's description, source, size, last sync, the packages it belongs to and
  its column list; a document's collection, type, size and its text. Both
  registry kinds also now say **which semantic model declares them**, or that
  nothing does — the trust question the sources row exists to answer, one
  level down. Cross-references are followable inside the panel (a metric
  offers the tables it reads, a term its see-also) with a Back step, and the
  page the chip used to navigate to is still one click away in the foot, in a
  new tab. The chip stays a real link, so cmd-click, middle-click and "open in
  new tab" are unchanged, and clicking the chip again closes the panel.

- **A page opened from a citation goes Back to the conversation, not to the
  Library.** Every door out of the panel — the foot's "Open the …", the
  provenance link to a semantic model — carries the chat session, and the
  destination's own back link becomes "Back to the conversation". Landing in
  the Library after opening a citation is the same defect the detail pages'
  crumb rule already names: "back" to somewhere the reader has never been,
  here in the middle of a session they were reading. Only a session id
  travels, never a URL — the server builds the one link out of it, so the
  parameter is not a redirect surface. The Library and the parent package or
  collection stay reachable as plain crumbs; only the arrow moves. This
  covers all three destination shapes: the detail pages through the shared
  macro, the Definitions list, and a semantic model's own page, each of which
  draws its back link differently.

  The four kinds answer to four different access rules, so the panel resolves
  nothing itself: one server read (`GET /api/chat/citation`) applies each rule
  through the code that already owns it. A metric is dropped when it reads a
  table outside the caller's stack; a table is gated on Data Package
  membership and its column list is filtered again by the table's access
  policy, through the same helper `/catalog/t/{id}` uses, so the panel and the
  page can never list different columns; the glossary is deliberately not
  narrowed, because a governed business term is vocabulary rather than data; a
  document resolves only inside collections the caller can reach, and its text
  comes from the collections preview endpoint, where the tiered-audience gate
  lives. A denial arrives as a 403 and the panel prints the server's own
  sentence, with nothing of the thing itself.

- **An open side panel now actually makes the conversation narrower, instead
  of covering it.** The rule that was supposed to do this has never worked in
  a live thread: the thread's header, messages and frosted edges are
  positioned absolutely, and an absolutely positioned child resolves `right:
  0` against its container's padding box — padding included — so the
  `padding-right` that was meant to push them moved nothing. The session-files
  drawer has therefore always sat on top of the conversation, hiding the end
  of every line and the right of the sources row. Both panels now share one
  declared width and the thread makes room for whichever is open. The two also
  share one right-hand slot: opening either closes the other.

  The panel's door also sits with the content now rather than at the floor of
  a full-height panel: on a three-line glossary term the one way out used to
  be six hundred pixels below the thing it was about, in empty space, styled
  as a footnote.

  The panel also carries the chip's own verdict — whether a tool call in that
  answer actually touched the thing it names. That signal is the reason the
  sources row exists, and the panel is now the chip's default destination, so
  without it a click on an "unverified" chip answered a doubt with an
  authoritative-looking definition and no trace of the doubt.

### Fixed
- **The Definitions link for a metric now lands on the metric.** The
  All-metrics tab filters on what a row says — name, display name,
  description, synonyms — and never on the registry id, but a `metric:`
  citation carries the id. The link built from it opened the page filtered to
  nothing for a metric that exists. It is built from the row's own name now,
  the rule the semantic-layer page's own back-link emitter already followed.
- **A citation that resolves to nothing no longer offers a door onto a dead
  page.** `/catalog/t/{unregistered-id}` is a 404 and a Definitions tab
  filtered to a name nothing carries opens empty; all three registry kinds
  now fall back to the registry's own list, labelled for what it is.
- **A table with no profile row now shows its columns on `/catalog/t/{id}`
  instead of an empty "What's inside".** The page's schema-introspection
  fallback was written as `BqAccess()`, whose constructor requires an argument
  — so it raised `TypeError` on every call, was swallowed by its own
  `except`, and has never once produced a column since it was added. The only
  trace was a warning in the log. It now builds the resolver through
  `get_bq_access()`, which resolves the configured projects and returns a
  not-configured stub on an instance with no BigQuery, so a local or
  materialized table introspects either way.

### Internal
- `app/web/catalog_view.py` holds the one column-resolution path (profile →
  schema introspection → access-policy filter) that `/catalog/t/{id}` and the
  citation panel both use.
- `DeclaringModels` in `app/web/semantic_layer_view.py` is the one walk over
  semantic-model documents that answers "which model declares this term or
  metric", scoped to the rows the caller may read; `/semantic-layer` built it
  inline.
- `newest_by_slug` in the same module is now the single definition of
  "which row does a semantic-model slug resolve to" — a slug is unique only
  within `(source, source_ref)`, and everything that links by one opens the
  newest readable row. The model list and the per-metric deep-link map each
  carried their own copy of that rule after being bitten by it; both now call
  the shared one.
- `resolve_document_url` in `app/chat/document_links.py` is now a thin wrapper
  over `resolve_document_file`, which hands back the matched corpus file and
  its collection, so a citation's file is resolved in exactly one place.
- `_readable_semantic_model_rows` moved from `app/web/router.py` to
  `app/api/semantic_models.py` as `readable_semantic_model_rows`, next to the
  `_can_read_model` check it is a sweep of.
