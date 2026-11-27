### Changed
- **The workflow designer keeps its conversation cached for an hour.** Its chat runs Claude Code with the 1-hour
  prompt cache, so a person who studies the diagram for a few minutes and comes back no longer pays to write the
  whole conversation into the cache again (about $0.24 on Opus 5.5 for a client workflow). A 1-hour cache write
  costs 2x the input rate instead of 1.25x; the LLM call ledger, the admin cost readouts and the daily chat spend
  now price those writes at that rate.

### Fixed
- **The workflow designer no longer looks up its own tools first.** The docker chat sandbox's Claude Code defers
  MCP tools on its own once there are many of them, even with `chat_tool_search` off, so every designer turn began
  with a tool search for `workflow_edit_preview`. The `agnes-foundation` server now marks the designer's workflow
  tools always loaded in a designer session, whatever the switch says. Other chats keep following the switch.
