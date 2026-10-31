### Fixed
- **With client navigation on (`spa_client_navigation`), an admin-only page now
  shows the "no access" state to a person who is not an admin**, instead of
  rendering the admin page around refused data. The client gate mirrors the
  route's `admin` / `requires` check from the bootstrap.
- **With client navigation on, an expired session now sends you to sign in from
  any page that loads its data through the app's API client**, not only from
  pages that open a record; you return to the page afterwards.
- **With client navigation on, the rail's account and help menus close when you
  pick a page from them**, instead of staying open over the rail and swallowing
  the next click.
- **A side panel's "open full page" button no longer reloads the document**
  (for example a data package's panel on Data packages).
- `LOCAL_DEV_MODE`: `/login?next=…` now returns to `next` instead of the home
  page.

### Internal
- Client-navigation smoke tests, one per page archetype (deep link, section
  crossing with back/forward, 401, 403, 404), run with the switch on and off
  after the frontend gates (`pnpm --dir web gates:nav`).
