### Fixed

- The chat's Session files drawer no longer lists an operator's own workspace
  template as files the conversation produced. The engine (kai-agent) listing
  skipped a hardcoded set of top-level names — the inventory of the template
  this repo ships — but the engine sandbox holds the whole template, so an
  operator whose `initial_workspace` materialises its own trees saw those
  files presented as deliverables instead. Observed on an instance whose
  template carries a per-data-package reference tree and a docs tree: roughly
  140 files the turn never wrote, with the actual answer buried under them.
  The engine listing's skip set is now derived from the same template tree
  the engine packs into the sandbox (the admin's synced template, else the
  bundled default), so a template can ship anything and stay out of the
  listing. A directory the template only RESERVED — one holding nothing but
  a `.gitkeep` — is deliberately not skipped: it exists so a turn can write
  there, and skipping it would hide the deliverable the drawer is for.
  `outputs/` is never skipped, a template tree the server cannot read still
  counts as template, and an unresolvable template falls back to the shipped
  set. The host listing is unchanged on purpose: a host session inherits only
  the shipped entries, so a top-level directory there with a template's name
  is the turn's own work and stays listed.
