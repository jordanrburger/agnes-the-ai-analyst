### Internal

- `GET /api/me/profile` returns the caller's profile page data in one typed read (account, group memberships, admin elevation, phone language, Telegram link, linked identity, session diagnostics), ready for the React `/me/profile` page. The display-name, admin-elevation and Telegram link endpoints now declare their response shapes.
