### Changed
- **In the `document` SharePoint read model, content built from SharePoint documents now follows those
  documents.** A digest, a corporate memory item and an agent memory note are shown only to people who can read
  every SharePoint document they were built from. A digest's next regeneration no longer builds on its previous text
  once a source document is gone. A memory proposal from conversations still applies automatically under
  `approval_policy: auto`, but only once Agnes knows which documents those conversations used. `agnes pull` ships
  knowledge packages without SharePoint content; a package built before the switch answers `403
  sharepoint_package_withdrawn` until it is rebuilt. The owner and admin lists of an agent's memory notes apply the
  same rule. Knowledge learned from laptop sessions and notes written outside an Agnes conversation are delivered
  as before, because Agnes cannot see which documents those sessions read. `collection` mode, the default, is
  unchanged.
