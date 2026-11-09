### Removed
- **The Jinja page chrome is gone.** Every page is served by the SPA document,
  so the six `base*.html` layouts, the Jinja rail and admin navigation
  partials, the server-side component macros other than the three the
  "Report a problem" dialog uses, and the scripts only the Jinja rail and
  Jinja pages loaded (`rail_*.js`, `chat_onboarding.js`, `identity.js`,
  `people_search.js`, `connection_repoint.js`, `enforcement_mode.js` and
  others) are deleted. An overlay template under `plugins.template_dirs` that
  extends a `base*.html` layout no longer renders.

### Internal
- Eight unused `--ds-*` tokens leave `design-tokens.css`; the tokens React and
  the reader pages read stay there. The macOS parity ledger and
  `scripts/dev/desktop_parity.py` read the React rail instead of
  `_app_rail.html`.
