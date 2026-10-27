### Changed
- **Collaborative Sessions answer faster while an agent works.** The context a session's agent may use is
  worked out once and reused for a few seconds by every tool call, model step and seat check of a turn,
  instead of being rebuilt from the database on each one, and a withdrawn contribution, an edited guard
  rail or a membership change takes effect at once on the instance that saw it and within seconds on the
  others. Building a turn's prompt reads its members in one query.
