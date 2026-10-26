### Fixed
- **Apps and Extraction no longer open while their feature is off.** With data
  apps off, `/apps` and `/apps/detail/{slug}` showed the Apps list with its New
  menu and failed a request to `/api/data-apps`; with SharePoint off,
  `/admin/extraction` failed two requests to the SharePoint extraction runs.
  In the new look each now shows the switched-off page (admins get a Turn on
  link to the setting); in the current look `/apps` and `/apps/detail/{slug}`
  answer 404 like `/admin/apps`, and `/admin/extraction` returns to the home page.
