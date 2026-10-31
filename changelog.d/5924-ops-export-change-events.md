### Added
- **The ops export records who changed what, so a change can be set against its effect.** Two new
  tables, `change_events_daily` and `change_events_recent`, count significant changes from the audit
  log (configuration, agents, prompts, documents, data sources, semantic models and memory review
  decisions) per day, change kind and actor class (the instance's own organisation, outside it, or an
  automated identity). A memory decision carries its proposal id, so it joins the proposal's check
  result. No e-mail address, user id, setting value or prompt text is exported. Documented in
  `docs/observability.md` → *Ops export*.
