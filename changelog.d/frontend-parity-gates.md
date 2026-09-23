### Fixed
- Admin → News: the sanitized preview iframe now carries an accessible name, so screen readers announce it instead of an unlabelled frame.

### Internal
- Frontend gates under `web/gates/`: a pixel-parity gate (Playwright + pixelmatch; every page against itself now, React pages against their `/_legacy` Jinja twin once a route flips), an accessibility gate (axe-core WCAG 2.1 AA with a shrink-only allowlist), a page manifest kept in step with the web router by `scripts/list_web_routes.py`, the `frontend-gates` workflow, and a post-edit hook branch that runs the design-system contract tests on template edits. Reference: `docs/frontend-gates.md`.
- Both gates navigate through one guard that requires a page to land on the path that was requested — not a silently-followed redirect — and to answer below 400, since an error page keeps the pathname and would otherwise be baselined and audited as the page itself. The gate server turns on every off-by-default page switch; a new one surfaces as a red gate naming the route.
- The manifest generator also reports any `app/web` route that renders HTML without declaring `response_class=HTMLResponse`: such a page is invisible both to the manifest and to its own freshness check, which would let a browser page ship with no gate covering it.
