### Changed

- The SharePoint browse and scope API now documents its responses. `GET …/sharepoint/connections/{id}/tree`, `…/tree/search` and `GET`/`POST …/scopes` declare `SharePointTreeLevel`, `SharePointTreeSearch`, `SharePointScopes` and `SharePointScope`. Unknown fields still pass through, and unset ones are left out, so the wire shape is unchanged.

### Internal

- Data sources: the staged React page gains the SharePoint wizard. It connects a tenant with an uploaded certificate, a server certificate or a client secret. It then picks the sites, libraries and folders to index (by browsing, searching, or adding a site by URL), and shares each scope's collection with groups, with an optional crawl date. A source's detail panel opens it again to add scopes or edit sharing. The page itself still serves the Jinja version.
