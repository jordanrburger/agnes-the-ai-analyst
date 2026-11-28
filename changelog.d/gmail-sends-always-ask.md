### Changed
- **Gmail sends, forwards, replies and filters always ask where approval levels are on.** At "Everything except
  critical" an agent no longer sends, forwards or replies to email, or creates a filter (which can forward mail
  permanently), without a card, also when an admin registered the tool under another name. An unattended run waits
  for the person; a headless API run, where nobody can answer a card, is refused.
