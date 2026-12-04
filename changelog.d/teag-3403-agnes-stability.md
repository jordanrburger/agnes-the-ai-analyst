### Fixed

- Copilot chats can connect to their Agnes tools when loading the source catalog takes longer than the initial protocol probe.
- Existing Copilot web conversations that need a new sandbox reopen faster by skipping a duplicate plugin export. The sandbox still receives the current plugins allowed in that conversation.
- Copilot chats with automatic model selection now get the full request upload window after the broker rechecks the ticket and budget. The broker records which dispatch phase timed out.
- A slow permission check for a parquet download no longer holds up unrelated API requests on the same worker.
- Agents with large tool catalogs load their connection settings faster when starting or resuming a chat.
- **Long conversations with document citations open faster.** Loading a conversation's messages
  worked out the reader's document access once per cited message, each time with its own
  database reads, so a long conversation slowed every other request on the instance while it
  loaded. It is now worked out once per page of messages.
- Opening an agent loads the selected conversation's history without also loading other agents' histories.
- Chat and agent pages load chart and code editor components when they are needed.
- Managed instances can serve versioned web files directly through Caddy and keep the previous version's files available to open browser tabs during upgrades.

### Internal
- Measure Copilot workspace lock and executor waits separately from plugin authorization, collection, and file writes.
