### Internal

- `web/mirrors.json` registers every React page that still has a Jinja twin at `/_legacy<path>`, with both heads and the CSS/JS files they share; `tests/test_frontend_mirrors.py` keeps it in step with `web/spa-routes.json`, the gate manifest and the served twin routes.
- Editing a file named in `web/mirrors.json` now hands the coding agent a notice naming the other head (`scripts/frontend_mirror_notice.py`, a `PostToolUse` hook in `.claude/settings.json`).
- `web/spa-routes.json` entries accept `"legacy": false` for a page built in React with no Jinja rendering; the structure, a11y-twin and pixel-twin gates skip its twin comparison.
- `FormPage` is removed from the archetype list until it is built; the frontend guidelines (`docs/frontend-spa.md`, `.claude/rules/`, the `agnes-conventions` web-page playbook, the builder agent and `REVIEW.md`) now state the archetype rule and how to build a feature while the migration runs.
