### Added
- **New `sharepoint.read_model` setting in Server config, the first step towards per-document SharePoint access.**
  `collection` (the default) keeps today's behaviour: who can read a SharePoint document is decided by the
  collection it sits in. `document` is the new mode. In this release it only hides SharePoint content: nobody
  sees it in search, file lists, previews, the knowledge graph, chat document links or digests and memory built
  from it, except an admin working in a browser session or with a full-access credential. The SharePoint
  collections themselves are still listed, with their file counts. Later
  releases add the per-document check that lets the right people in again. Documents that did not come from
  SharePoint, such as uploads, stay visible to their usual readers in both modes.
- A background job classifies every existing document by where it came from. It starts when someone first tries to
  switch from `collection` to `document`, and the switch is refused (`sharepoint_origin_classification_pending`)
  until that job has finished, and on an
  instance still running the DuckDB app-state backend (`requires_postgres_backend`). Switching back is never
  refused.
