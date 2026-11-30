### Added
- **With Brain autopilot on, conversations get company memory as Brain pages.** A new conversation
  receives the index of every Brain page the person may read (title, link and "In short" lines,
  sized to the organisation share of the memory budget) instead of the ranked list of facts; at the
  first web chat question the best-matching page is loaded in full, and the agent opens any other
  page with the new `brain_page` MCP tool (`GET /api/brain-pages/read`, `agnes memory page`). Company
  facts reach everyone whatever their memory domain; group, person and agent scopes and the
  restricted-source guard still apply. A fact in an open conflict is delivered with "Disputed:
  <name> says <statement>. Being decided." Delivery and page reads are recorded for the "Was the
  fact used?" report. Behind the rollout switch `brain_autopilot`; off, delivery is unchanged. See
  `docs/corporate-memory-v2.md` → *Delivery from Brain pages*.
