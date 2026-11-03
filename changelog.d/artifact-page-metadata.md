### Added
- Pages of an artifact can now carry a summary and keywords on each version, like the homepage: in the editor's Publish
  dialog, with `--summary` and `--keywords` on `agnes artifact page create` and `page update`, and through the page
  tools and routes. They appear in the page list, the artifact's knowledge view and search, and travel in an export
  and import. Leaving keywords out keeps the previous ones; an empty list clears them. Behind
  `artifact_knowledge_spaces`; deploy this release with the web service and workers stopped while the migration runs.
