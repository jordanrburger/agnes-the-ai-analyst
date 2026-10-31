### Fixed
- **With client navigation on (`spa_client_navigation`), an expired session now
  sends you to sign in from every request the app makes**, not only from the
  pages' data loads: uploads, previews (table samples, chat files and
  citations), the agent conversation tabs, data-app file uploads, and the API
  calls of the avatar looks and the Artifact editor's design systems. You
  return to the page afterwards.

### Internal
- `web/`: direct `fetch` calls go through `sessionFetch`
  (`web/src/api/sessionExpiry.ts`), every `createApiClient` carries the 401
  middleware, and ESLint refuses a bare `fetch`.
