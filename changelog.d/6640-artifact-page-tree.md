### Added
- **Artifact pages can sit under one another (off by default).** Behind the new rollout switch
  `confluence_import` (#6640), an Editor can move a page under another page of the same artifact
  or back to the top level, and create a page under a parent, with `agnes artifact page move`,
  `agnes artifact page create --parent`, the MCP tool `artifact_page_move` and
  `POST /api/artifacts/{id}/pages/{page}/move`. The tree holds up to 11 levels, refuses cycles,
  and a trashed page's child pages move up one level and stay live. Every page item now carries
  `parent_page_id`. A ZIP export keeps the tree (`parent_id`, required capability `page_tree`);
  an archive without a tree is unchanged for older servers, and an archive that needs the tree is
  refused while the switch is off. With the switch off the page list keeps its flat order.
