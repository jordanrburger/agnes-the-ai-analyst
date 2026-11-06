### Added
- **Artifacts, tables and metrics can be graph evidence while SharePoint permissions are read per document.**
  A new switch, **Use artifacts and tables as graph evidence with per-document permissions**
  (`graph.source_anchors_document_mode`, off by default, under Knowledge → Knowledge Graph), lets
  `graph.source_anchors` work in document mode. Each read still asks the source's own access rule, record
  nodes keep their names and counts for readers who may open the source, and reads of one relationship type
  start from that type's own edges so they fit the time limit. Off, anchored claims stay hidden from everyone
  in document mode, as before. Leave it off until the faster document-mode facets and type map are released:
  until then the Knowledge Map can fail for people who can open most documents, and a search for one record
  type is slow for them.
