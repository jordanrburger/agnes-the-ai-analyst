---
paths: ["web/src/**", "app/web/templates/**", "app/web/static/**", "web/spa-routes.json", "web/mirrors.json"]
---

# Frontend mirrors

A page flipped to `"spa": true` has two heads: the React route and its Jinja
twin at `/_legacy<path>`, kept until the twin is retired. `web/mirrors.json`
is the one list of those pairs — which files form each head, and which files
both heads load. Look a page up there; this rule never lists pages.

- **A change to a mirrored page changes both heads in the same change.** A
  new record field, action or label lands in the template and in the React
  feature together; the structural-parity gate fails the pair otherwise.
  Compare the pair before pushing:
  `pnpm --dir web gates:structure -g '<path> has'`.
- **A file under `shared` is loaded by both heads.** An edit to it changes the
  React page and its `/_legacy` twin at once — check both.
- **A flip adds its entry** (`path`, `legacy`, `flipped`, `jinja`, `react`,
  `shared`, every route stylesheet under `shared` with a note), and retiring a
  Jinja twin removes it. `tests/test_frontend_mirrors.py` fails a flipped
  route with no entry, an entry for a page that is not flipped, or a named
  file that no longer exists.

After an edit to a registered file, the post-edit hook
(`scripts/frontend_mirror_notice.py`) names the other head and the compare
command.
