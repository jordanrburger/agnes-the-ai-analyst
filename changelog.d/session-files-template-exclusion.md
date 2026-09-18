### Fixed

- The chat's Session files drawer no longer lists the workspace template as
  files the conversation produced. Both listings (host and engine) skipped a
  hardcoded set of top-level names — the inventory of the template this repo
  ships — so an operator whose `initial_workspace` materialises its own trees
  saw those files presented as deliverables instead. Observed on an instance
  whose template carries a per-data-package reference tree and a docs tree:
  roughly 140 files the turn never wrote, with the actual answer buried under
  them. The skip set is now derived from the caller's workspace, so a template
  can ship anything and stay out of the listing. A directory the template only
  RESERVED — one holding nothing but a `.gitkeep` — is deliberately not
  skipped: it exists so a turn can write there, and skipping it would hide the
  deliverable the drawer is for. `outputs/` is never skipped, and an
  unreadable or absent workspace falls back to the shipped set, so the failure
  mode is showing more rather than hiding a deliverable.
