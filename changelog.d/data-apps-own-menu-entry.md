### Changed
- Data apps are now called **Apps** and have their own entry in the menu. `/apps` shows the list in the same layout as Artifacts (cards or table, tabs All I can see / My apps / Shared with me, search, Filter, Display) instead of redirecting to the Library.
- An app's page has an icon header, an Open button, Copy link in the menu, collapsible sections with Expand all / Collapse all and a "Who sees what" panel beside them.
- The Library lists a hosted app only once its current deployment has been approved; linked apps stay listed.
- Apps can be found by their description: `GET /api/data-apps?q=`, `agnes app list [SEARCH]` and the MCP tool `data_apps_list(query=)` match words in the name, slug, description and owner. An app without a description offers to add one on its page.
- Clicking an app on the Apps page opens a side panel with its description, status, access, owner and recent activity (deployments for its owner), with Open, Copy link, Share and Settings. Logs, deployments and secrets stay on the app's page.
- An app's card shows a picture drawn from its name in the Agnes colour, with an icon picked from the words in the name; an owner can upload a cover image (PNG, JPEG or WebP, up to 5 MB) in the app's settings, which needs the app files object store.
- Save buttons on settings forms stay grey and inactive until something is edited, then turn blue.
