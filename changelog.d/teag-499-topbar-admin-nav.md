### Changed
- **Admin pages in the top bar layout stay in one page under client-side
  navigation.** With `spa_client_navigation` on and `nav_style: topbar`, the
  admin sidebar is drawn by the React app instead of the server, so moving
  between admin sections no longer reloads the page. Sections, the active row,
  the open group remembered per browser, API docs and the instance name work
  as before. With the switch off nothing changes.
