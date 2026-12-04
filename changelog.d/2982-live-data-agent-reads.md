### Changed
- **Agents read a per-reader report's numbers fresh, as the page does.** With
  the `artifact_live_direct` switch on, `agnes artifact query`, the MCP
  `artifact_query` tool and the chat tools that use it compute a per-reader
  report's query for the person they act for on every read and keep nothing,
  instead of answering from a kept result that only a browser refresh
  renewed. Each read counts as one opening of the report against that
  person's daily limit, a repeat or a retry included; filtered runs answer at
  once with `status` `ready` or `failed` and cannot be polled later.
  `agnes artifact data` and `artifact_data` list such a report's queries as
  computed on read, and the live-data status says `computed_on_read`. Reports
  that read data from connected tools keep the earlier behaviour, and Home
  pins keep showing the numbers last kept for their owner, so loading Home
  spends no openings. Switch off: unchanged. See /documentation/artifacts.
