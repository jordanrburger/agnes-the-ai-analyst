### Fixed

- Copilot chats can connect to their Agnes tools when loading the source catalog takes longer than the initial protocol probe.
- Existing Copilot web conversations that need a new sandbox reopen faster by skipping a duplicate plugin export. The sandbox still receives the current plugins allowed in that conversation.
- Copilot chats with automatic model selection now get the full request upload window after the broker rechecks the ticket and budget. The broker records which dispatch phase timed out.
- A slow permission check for a parquet download no longer holds up unrelated API requests on the same worker.
- Agents with large tool catalogs load their connection settings faster when starting or resuming a chat.
