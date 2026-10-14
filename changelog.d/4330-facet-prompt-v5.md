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
- **Session analysis notices what users say about themselves.** With
  corporate memory on, the signals prompt records a personal
  `user_stated_self` signal (a user's role, team, work, plans or standing
  preferences; never sensitive categories), at most three per conversation
  and outside the organization's cap of five. Capture discards it until
  personal memory capture ships.
