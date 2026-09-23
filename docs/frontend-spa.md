# Web frontend — SPA pages (React, `web/`)

Agnes serves two kinds of HTML page from the same FastAPI process:

- **Jinja pages** — the default; recipe in
  [`architecture.md`](architecture.md) → *Extending the Platform → New Web
  Page*. Nothing about them changed.
- **SPA pages** — a server-rendered *shell* (`app/web/spa.py`) that keeps the
  admin chrome, the theme, the CSRF cookie and the auth guard, and mounts a
  React route inside `<div id="agnes-spa">`. Which paths are SPA pages is
  owned by the server: `web/spa-routes.json`.

The rule that makes gradual migration safe: **a flipped page keeps its Jinja
twin at `/_legacy<path>`**, permanently, so the two renders can be compared
side by side. The parity and accessibility gates that diff them automatically
are a separate change and are not in the repo yet; until they are, every route
entry stays `spa: false` and React ships unflipped.

## Layout

| Path | What lives there |
|---|---|
| `web/spa-routes.json` | The route list. One entry per SPA-capable path: `path`, `spa` (flag), `title`, `chrome`, `guard`, `admin`, `stylesheets`. Read by `app/web/spa.py` at import. |
| `app/web/spa.py` | Shell router: `/path` (when `spa: true`), bootstrap JSON, Vite manifest → `<script>`/`<link>` tags. |
| `app/web/templates/spa_shell_admin.html`, `spa_shell.html` | The two shells. Never put page copy here. |
| `web/src/routes/**` | TanStack file routes. `web/src/routeTree.gen.ts` is generated — commit it, never edit it. |
| `web/src/features/<page>/` | Page components, API wrappers, tests for one page. `web/src/features/knowledge-digests/` is the worked example. |
| `web/src/api/client.ts`, `web/src/api/schema.d.ts` | `openapi-fetch` client; the schema file is generated from `tests/snapshots/openapi.json` by `pnpm gen:api` — commit it, never edit it. |
| `app/web/static/spa/` | Vite output. Gitignored; built by CI, the Docker `web` stage and `pnpm build` locally. |

## Adding a page (or flipping an existing Jinja page)

1. **Type the API it needs.** Every route the page calls must have a
   `response_model`. Run `make update-openapi-snapshot`, then
   `pnpm --dir web gen:api`; commit both generated files.
2. **Add the route entry** to `web/spa-routes.json` with `"spa": false`, the
   page's `<title>` text, `chrome`, the flag-guard name (a key in
   `app/web/spa.py`'s `GUARDS`) and the page stylesheets it needs.
3. **Extract the page's `<style>` block** (if any) to
   `app/web/static/css/<page>.css`, link it from the Jinja template and list
   it in `stylesheets`. Run `tests/test_design_system_contract.py` — the
   extracted CSS is now subject to the raw-hex guard.
4. **Write the React page** under `web/src/features/<page>/` and the file
   route under `web/src/routes/`. Copy text, ids, classes and DOM order from
   the Jinja template; reuse the page CSS. Component tests with vitest.
5. **Add the `/_legacy` mirror** to `app/web/router.py` (stack
   `@router.get("/_legacy<path>")` above the existing decorator) and declare
   `GET /_legacy<path>` in `src/audit_posture.py`.
6. **Flip** `"spa": true` — only once the parity gates exist and are green.
   Re-point the server-rendered assertions in the page test to
   `/_legacy<path>` and add a shell test in the same change.

## Dev loop

```bash
pnpm --dir web install          # once
pnpm --dir web dev              # Vite on :5173
AGNES_SPA_DEV_SERVER=http://localhost:5173 uvicorn app.main:app --reload
pnpm --dir web check            # lint + format + typecheck + test + build — what CI runs
```

With `AGNES_SPA_DEV_SERVER` set the shell loads the bundle from Vite (HMR)
instead of the manifest. Unset, it serves the last `pnpm build`.

## Gotchas

- **Never fetch relative URLs in tests** — Node's `Request` rejects them; pass
  `'http://localhost'` as the client's `baseUrl` in vitest.
- **`cleanup` is not automatic.** vitest runs without `globals`, so Testing
  Library registers no auto-cleanup; `web/src/test-setup.ts` calls
  `afterEach(cleanup)` for the whole suite. Without it every `render()` leaks
  into the next test's DOM.
- **Never bypass the shell's bootstrap** — the CSRF token, flags and the
  instance name come from `#agnes-bootstrap`; do not read cookies from JS.
- **No new Tailwind preflight on the shell** — `.tailwindcss-preflight` is
  scoped to the Radix portal container so legacy chrome is untouched.
- **Do not fix legacy quirks in the React twin alone.** A wrong string in the
  Jinja page is reproduced by the React page until both are fixed in one
  change, otherwise the parity comparison diverges for the wrong reason.
- **Generated files fail CI when stale**: `git diff --exit-code --
  src/api/schema.d.ts src/routeTree.gen.ts` runs in the `web` job.
