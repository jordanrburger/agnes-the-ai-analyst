### Added
- Web pages can now be served as a React single-page application. `web/spa-routes.json` is the server-owned list of which paths React owns; each one renders a shell that keeps the existing page chrome and hands the bundle a bootstrap payload (user, CSRF token, instance name, route list). No page is flipped yet — the list ships with the pilot route still on Jinja — and a page whose bundle is missing shows a visible notice rather than failing.
- Every page that moves to React keeps its Jinja rendering at `/_legacy<path>`, so the two can be compared side by side. `/admin/knowledge-digests` is the first, now also reachable at `/_legacy/admin/knowledge-digests` (admin-only, as before).
- A frontend toolchain under `web/` (pnpm, Vite, React, TanStack Router) builds that bundle, with an API client typed directly from the OpenAPI schema so a server-side contract change surfaces as a build error. The build output is produced in CI and in the Docker image, never committed.

### Changed
- Bundle assets are served with a one-year immutable cache. Their filenames carry a content hash, so a changed file is always a new URL and the `?v=` cache-buster other static assets need does not apply to them.
