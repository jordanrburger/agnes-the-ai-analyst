### Changed
- **The Activity center leaderboard ranks people by prompts, not active days.**
  Each row shows prompts, tokens and active days; the sessions column is gone,
  because auto-compaction splits one piece of work into several sessions while
  a few long sessions can use most of the tokens. Ties still share a rank.
  `GET /api/me/stats/summary` returns `prompts` and `tokens` on every
  leaderboard row instead of `sessions`.
