### Changed
- The usage pages no longer show a dollar figure for a model Agnes has no
  price table for (for example a Codex model in an uploaded session): its row
  and its sessions say "unknown (no price table)", and the total reads
  "$X + unknown" — or just "unknown" when nothing could be priced — instead of
  counting it as $0. `GET /api/me/stats/tokens` reports `cost_complete` in its
  totals. An unrecognised Claude alias keeps the conservative estimate, and
  the spend cap is unchanged.
