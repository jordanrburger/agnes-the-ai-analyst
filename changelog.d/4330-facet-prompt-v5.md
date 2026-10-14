### Changed
- **Session analysis re-analyses every conversation once, with defined
  outcomes, failures and sentiment.** The facet prompt now defines each
  outcome type and failure type instead of naming them, and judges sentiment
  only from the user's own messages after their request, with a new
  `no_reaction` level as the default for a user who sent nothing evaluative.
  The page's sentiment breakdown, the sentiment filter and the Audit
  contradiction check now read multi-turn conversations only, and the
  contradiction check compares the verdict with sentiment instead of the
  estimated satisfaction score, which the prompt no longer asks for (older
  rows keep their score). The prompt version moves to 2 with corporate memory
  off and to 5 with it on, so each instance re-analyses its conversations
  once, at the per-conversation cost the backfill estimate on
  `/admin/session-analysis` shows.

### Internal
- Session analysis keeps the personal `user_stated_self` knowledge-signal kind
  out of the facet row and the memory capture ledger, and parses it under its
  own cap of three. The prompt does not ask for it yet.
