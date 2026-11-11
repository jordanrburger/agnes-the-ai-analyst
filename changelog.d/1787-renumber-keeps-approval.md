### Internal
- **A migration renumbered by the `migration-renumber` bot keeps its approval
  and runs a short CI.** When the push history shows the bot merged `main` into
  the approved head and changed nothing beyond both sides and `migrations/`,
  the Devin approval bridge no longer withdraws its approval waiting for a new
  Devin review, and the PR's `test` check runs the renumber lane instead of the
  selected suite. Off until the repository variable
  `MIGRATION_RENUMBER_BOT_USER_ID` names the bot's user id.
