### Fixed
- **A chat answer now credits the corporate-memory item it relied on, however
  the item reached it.** Before, an answer built from an item already loaded
  into the conversation, without a `knowledge_search` call, showed
  "Sources — none declared", and the item's usage record never showed it as
  used. The sources block gains a `memory: <item id>` claim, and the
  corporate-memory rules file and the workspace prompt tell the agent to use
  it. A claim shows in the Sources row, by the item's title, only when the
  item was given to that conversation and the reader can still see it.
  Otherwise it is dropped and its title is never shown. A shown claim records
  the item as used in `memory_item_usage`, which the Impact view counts.
- The sources block also accepts `decision: <id>` for a Company Decision. It
  shows only when the decision is active and within the reader's audience.
