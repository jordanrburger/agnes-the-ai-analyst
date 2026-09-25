### Fixed

- The shared avatar, timestamp and glyph helpers (`identity.js`,
  `datetime.js`, `kind_glyph.js`) now load from `<head>`
  (`_shared_globals.html`) instead of with `defer` from the end of `<body>`.
  Pages call them from inline `<script>` blocks whose `fetch` can resolve
  before a deferred script has run, so whether a page worked depended on how
  fast the API answered. `/admin/users` had already been moved behind
  `DOMContentLoaded`; the same race still silently left `/admin/adoption`
  with no table at all (its `.catch()` swallowed the error), and could blank
  the account detail, MCP tool grants and corporate memory pages, whose row
  builders call the glyph set the same way.
  `tests/test_inline_scripts_do_not_race_deferred_globals.py` fails on any
  shared global that an inline page script reaches while it is deferred, not
  loaded on that page at all, or loaded after it.
- The account detail page no longer leaves every section stuck on its loading
  placeholder when the avatar helper is missing. Rendering the identity circle
  ran first and unguarded, so one blocked asset aborted the page's loader
  before a single section had been requested.
