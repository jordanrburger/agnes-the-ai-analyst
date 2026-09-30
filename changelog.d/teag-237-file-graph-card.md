### Added
- **A file's page now shows what the knowledge graph learned from it.** On
  `/library/{slug}/f/{file_id}`, a new **Knowledge graph** section lists the things the file names
  (grouped by type: clients, engagements, people…), the values this file
  states for each, the relationships it states, and the verbatim quotes
  behind every row, one click away. Only this file's own evidence is shown;
  when another document the reader can open gives a different value, the
  attribute says "differs elsewhere" and names that value and the document
  stating it, linked. Files the graph looked at
  but took nothing from say why in plain words (not extracted yet, will be
  retried, no readable text, extraction failed — the recorded reason is
  shown to admins); an exact copy of another document says its facts live
  on that document. Described in the user guide's *Finding and adding data*
  page. A file in an ordinary uploaded collection the graph never reads
  shows no card. Someone who can open the file only because it was shared
  with them on its own sees what that file says, and nothing from the rest
  of its collection: an entity is named for them only when its sole
  recorded name is the one this file used, otherwise the row reads
  "Unnamed".
  Loaded after the page paints from the new fragment
  `GET /library/{slug}/f/{file_id}/facts`, behind the existing `graph`
  switch and Postgres-only like the rest of the graph
  (`GraphPgRepository.file_graph_summary`).

### Fixed
- **The collection page's Facts section is drawn as a panel again.** It
  loads after paint into a placeholder, and the panel styles only apply to a
  section sitting directly in the main column, so it rendered unboxed while
  every card around it had one. The loader now swaps the placeholder for the
  section instead of filling it.
- **The collection page's Facts section is a compact list instead of a card
  per fact**, one hairline-separated row each, in the same type scale as the
  file page's card.
- **The collection page's Facts section names things instead of showing graph
  ids.** `client:northwind-trading` reads "Northwind Trading", type counts
  pluralize properly ("2 people", not "2 persons"), and attribute and edge
  keys read as words (`owned_by` → "owned by") — the same wording the file
  page's card uses.
