### Fixed
- **Deleting a linked app now says it keeps the groups that can open it.** The
  admin Apps page's delete dialog, the data apps guide, `agnes app delete
  --help`, the MCP tool `data_app_delete` and the `DELETE /api/data-apps/{slug}`
  description said deleting an app also deletes its sharing. That holds for an
  app Agnes hosts; a linked app loses only its registry entry and its
  collaborators and keeps the groups that can open it, which get it back when
  an MCP server lists it again under the same slug (an app linked again by hand
  starts shared with nobody). The dialog for a linked app also no longer says the app is
  stopped and its code deleted, and the dialog for a hosted app now says its
  drafts, files, secrets and sharing are deleted. Behaviour is unchanged.
