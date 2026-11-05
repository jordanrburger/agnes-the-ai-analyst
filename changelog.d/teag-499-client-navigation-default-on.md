### Changed
- **The menu now stays in place when you move between pages.** Client
  navigation (`spa_client_navigation`, *Menu drawn by the app* under Look &
  feel) is on by default: the app draws the rail and the admin navigation
  itself, so moving between pages no longer reloads the whole page. An admin
  who wants the previous behaviour turns it off in `/admin/server-config`; an
  instance that already set `instance.client_navigation: false` stays off.
