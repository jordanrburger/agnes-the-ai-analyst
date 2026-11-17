### Added
- **A client's IT script can register and remove the SharePoint sites it grants, with a narrow token.**
  For tenants that grant the Agnes app one site at a time (Sites.Selected), an admin names a service account
  on the SharePoint connection (`agnes admin sharepoint site registration`) and mints it a token that carries
  only `write:sharepoint-sites:<connection-id>` from the service account's **Mint token** dialog (kind **SharePoint site
  registration**). With that token the script adds a site by URL, removes it, and lists what it
  registered (`/api/sharepoint/connections/{id}/sites`, `agnes admin sharepoint site add|remove|list`). A site
  SharePoint refuses answers `409 site_not_granted`, so the token cannot widen access. Each site gets its own
  collection, named after the site and granted to the connection's preset groups (registration is refused
  until at least one is set), and the next scheduled crawl picks it up. Removing a
  site, or a crawl confirming with a fresh lookup that the app's grant on a registered site is gone, purges the
  site's documents, chunks, extracted facts and collection. Behind `features.sharepoint_site_registration`,
  off by default. See [SharePoint](/documentation/admin-sharepoint).
