### Added

- The knowledge graph records which document each entity name (alias) came from. New admin command `agnes admin graph alias-provenance rebuild` (`POST /api/admin/graph/alias-provenance/rebuild`, with `--dry-run`) matches names recorded before this release to their documents; run it once before switching `sharepoint.read_model` to `document`.

### Changed

- Under `sharepoint.read_model: document`, every entity name in the knowledge graph (search, entity pages, Library facets and the entity filter) comes from a document the reader can open, a SharePoint-only entity stays unknown to a reader who can open none of its documents even when an admin revealed it, and Library facets leave out entities an admin marked wrong or restricted. Nothing changes under the default `collection` read model.
