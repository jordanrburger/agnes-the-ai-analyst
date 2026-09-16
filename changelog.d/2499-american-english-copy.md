### Fixed
- **Product copy settled on American English spelling.** A sweep of the web
  UI (templates, JS) and CLI/API user-facing strings fixed British forms —
  "behaviour" → "behavior", "colour" → "color", "catalogue" → "catalog",
  "organisation" → "organization", "summarise"/"analyse"/"recognise" → the
  `-ize`/`-yze` forms, "licence" → "license", "initialise"/"normalise"/
  "serialise" → "-ize" — in labels, hints, CLI `--help` text, and error
  messages (`tests/snapshots/openapi.json` regenerated for the docstrings
  that feed it). A new guard, `tests/test_product_copy_locale.py`, checks
  every rendered string in `app/web/templates` and `app/web/static/js`/`css`
  (comments and vendored code excluded) against the same word list so a
  British form does not silently ship again.

### Changed
- **Generated content — chat replies and documents an agent writes to
  `outputs/` — now follows the same American-English convention explicitly**,
  rather than leaving spelling to the model's own default. Both prompt
  carriers state it: the default workspace prompt
  (`config/claude_md_template.txt`, a new "## Rules" bullet) and every named
  agent persona (`app/chat/agent_profile.py`'s new `WRITING_LOCALE_RAILS`,
  appended unconditionally alongside the existing data-access floor). An
  admin override of the workspace prompt (`/admin/workspace-prompt`)
  replaces the shipped template wholesale, so the rendered override gets the
  same rule appended unless it already states it (`src/claude_md.py`'s
  `WRITING_LOCALE_RULE`) — a customized prompt no longer drops the
  convention.
