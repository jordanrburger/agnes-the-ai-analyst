### Changed
- **Session analysis groups conversations by what your instance actually does.** The fixed
  nine-value task categories are replaced on `/admin/session-analysis` by the Conversation Themes
  and Conversation Categories discovered from the instance's own conversations: a **Themes**
  table and a **Categories** table, with conversations not in a Category counted as **Unplaced**.
  `GET /api/admin/session-analysis/summary` returns `by_theme` and `by_category` (rows carry
  `category_id`, `category_name`, `theme_id`, `theme_name`) and a `taxonomy` availability; until
  Topics are placed in Categories the page shows **No Conversation Categories yet** with the reason
  instead of an empty table.
- **BREAKING** The `category` filter on `/api/admin/session-analysis/facets`, on
  `/api/admin/sessions/list`, `/search` and `/kpis`, and `agnes admin sessions … --category` now
  means Conversation Category, matched by id or name; `__unplaced__` replaces `__unclassified__`.
  A session's `outcome.category` is the Category's name and gains `category_id`. Facet rows gain
  `placement`, `topic_*`, `category_*` and `theme_*` and no longer carry `task_category`; topic
  member rows drop it too.
- **BREAKING** The audit check `uncategorised` is renamed `unplaced` (the `flag` value and the
  `audit` field) and now counts the Unplaced conversations (no Conversation Category, probes
  excluded); it counts nothing until the taxonomy is available.
- Recurring capability-gap issue reports are grouped by Conversation Topic, named by its id,
  instead of by task category. A gap filed under an old category key gets no more evidence; it
  recurs as a new report under its Topic.
