### Added
- **A collection now says which connected system it mirrors.** Every
  collection surface carries a `source` — `{type, type_label, connection_name,
  paths, label}` for a collection a connector feeds (SharePoint today), `null`
  for a hand-uploaded one — on `GET /api/collections` and
  `GET /api/collections/{id}`, in the MCP `collections_list` /
  `collection_get` results, as a SOURCE column in `agnes collections list`
  and a `Source:` line in `agnes collections show`, on the Library folder row
  and in the collection page's rail. Derived from the connection's own scope
  pointer at read time, never stored on the row, so an orphaned collection
  drops it at once and any future file connector gets it for free
  (`src/collection_sources.py`). A collection minted by the SharePoint bulk-add
  wizard also gets a `SharePoint · <connection>` description instead of none.
- **The Workspace Prompt lists the caller's collections with their source.**
  The "Documents" section opens with an RBAC-filtered inventory
  (`collections.items` / `collections.total` placeholders, mirrors first,
  capped at 15 with a pointer to `collections_list` for the rest), so the
  collection name and the system it mirrors sit in one line before the first
  tool call.

### Changed
- **The agent is told that connected file sources ARE collections.** The
  shipped Workspace Prompt, the persona document rails, the MCP
  `collections_list` wire description and the MCP server instructions now
  say the same thing: content "in SharePoint" or "the shared drive" is
  reachable only through the collection tools; there is no mount, connector
  CLI or Microsoft 365 MCP server to look for, and finding none says nothing
  about access. Fixes the live incident where an agent asked for an SOW in a
  SharePoint-mirrored collection checked `/mnt` and `rclone`, found nothing
  and told the user it had no SharePoint access (TEAG-21).
