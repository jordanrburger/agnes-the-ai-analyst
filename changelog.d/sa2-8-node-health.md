### Added
- **Admins can read the health of each Conversation Topic, Category and
  Theme.** `GET /api/admin/session-analysis/taxonomy/health?level=&days=`
  returns, per node: conversations and users, success rate, the behavioural
  share of failures and the failure-type mix, memory signals per conversation
  by kind, the `knowledge_missing` count, and the share of conversations that
  memory reached. Conversations and their signals count toward the node their
  current path places them under. Postgres app-state only. See
  `docs/session-analysis.md` → *Node health*.
