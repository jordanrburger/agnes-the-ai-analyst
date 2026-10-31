### Changed
- **Marketplace plugin, skill and agent detail pages are now React.** The six
  routes under `/marketplace/flea/…` and `/marketplace/curated/…` show the
  React page with the same sections and owner actions as before; a skill or
  agent inside a plugin now links back to All skills or All agent templates, as
  the old page did. Their Jinja templates and `/_legacy` twins are removed.
