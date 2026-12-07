### Added
- Collections search can count the documents that mention a word or phrase: pass `count_mentions` (REST, MCP) or `--count-mentions` (CLI) and the answer says how many readable documents contain it, lists up to 50 with one passage each, and says when the count is incomplete. Rollout switch `collections_mention_count`, off by default, Postgres only.
