### Added

- **A rollout switch for client-side navigation: `instance.client_navigation` (`spa_client_navigation`, off by default).** When it is on, the React app draws the app rail and the admin navigation on React pages, so the rail and the active row stay in place when you move between pages of the same section. With it off, pages render the server rail exactly as before. This first step covers the primary rows, admin mode, and the account and help menus. Recent chats, the setup steps and the top-bar layout keep the server rail until the next step (TEAG-498).
