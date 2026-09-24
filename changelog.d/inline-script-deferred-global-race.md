### Fixed

- `/admin/users` no longer renders "Failed to load people: AgnesIdentity is
  not defined" instead of the people table. The shared avatar and timestamp
  helpers (`identity.js`, `datetime.js`) were loaded with `defer` from the end
  of `<body>`, but pages call them from inline `<script>` blocks whose `fetch`
  can resolve before a deferred script has run — so whether the page worked
  depended on how fast the API answered. Both now load from `<head>`
  (`_shared_globals.html`), which puts them before the markup that calls them
  instead of after it. The same race silently left `/admin/adoption` with no
  table at all (its `.catch()` swallowed the error) and would have thrown on
  `/admin/users` again for any account with a last pull time.
  `tests/test_inline_scripts_do_not_race_deferred_globals.py` fails on any
  shared global that an inline page script reaches while it is deferred, not
  loaded on that page at all, or loaded after it.
- The same page's group chips could blank the table for a second reason: each
  row's chip is built with `AgnesKindGlyph.groupGlyph()` from inside that very
  `GET /api/users` handler, and the shared glyph set also loaded from the end
  of `<body>`. It loads from `<head>` with the other two helpers now, which
  also closes the same window on the account detail, MCP tool grants and
  corporate memory pages, whose row builders call it the same way.
- The account detail page no longer leaves every section stuck on its loading
  placeholder when the avatar helper is missing. Rendering the identity circle
  ran first and unguarded, so one blocked asset aborted the page's loader
  before a single section had been requested.
- Each row's active toggle on `/admin/users` now carries its own accessible
  name. The switch is a label-less slider, so a screen reader announced every
  row's toggle identically; the name now names the person it belongs to.

### Internal

- `/admin/users` is gated by the pixel-parity gate again — the skip existed
  only to describe this defect — and joins the a11y baseline. Unskipping it
  surfaced 19 findings: the toggle above was fixed at source, and the
  remaining 18 are the paper theme's known muted-text and primary-colour
  contrast tokens, recorded in `web/gates/a11y-allowlist.json` with the same
  reasons the rest of the baseline gives them.
