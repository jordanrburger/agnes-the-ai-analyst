### Fixed
- Admin → News: the sanitized preview iframe now carries an accessible name, so screen readers announce it instead of an unlabelled frame.

### Internal
- Frontend gates under `web/gates/`: a pixel-parity gate (Playwright + pixelmatch; every page against itself now, React pages against their `/_legacy` Jinja twin once a route flips), an accessibility gate (axe-core WCAG 2.1 AA with a shrink-only allowlist), a page manifest kept in step with the web router by `scripts/list_web_routes.py`, the `frontend-gates` workflow, and a post-edit hook branch that runs the design-system contract tests on template edits. Reference: `docs/frontend-gates.md`.
- Both gates assert that a page lands on the path that was requested rather than following a redirect silently — without it a route whose feature switch is off would have been compared and audited as the home page. The gate server turns on every off-by-default page switch; a new one surfaces as a red gate naming the route.
