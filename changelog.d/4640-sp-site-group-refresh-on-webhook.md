### Changed
- **SharePoint site-group membership changes take effect within about two minutes in the `document`
  read model.** A drive change notification now also queues a refresh of the site groups of that drive's site,
  at most one per site every 30 seconds, so adding a person to a SharePoint site group or removing one no
  longer waits for the scheduled membership refresh. No new Microsoft consent is needed. The `collection`
  read model is unchanged.
