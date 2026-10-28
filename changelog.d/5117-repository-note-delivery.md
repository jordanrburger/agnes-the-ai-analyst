### Added
- **Notes drawn from a Personal Knowledge Repository reach only the person's own private conversations.**
  Behind the new rollout switch `knowledge_repository_capture` (off), a personal Memory Note whose
  source is the person's repository is delivered only to a conversation that is theirs alone, on their
  default agent or an agent they own, whose origin is their own chat, their own token or their own
  schedule; the first such note makes the conversation private, as a repository read does. A Slack
  direct message, a shared conversation, a conversation someone else joined, an agent-to-agent thread,
  every agent notebook and the laptop copy (`agnes pull`) receive none. These notes get their own part of
  the personal share of the memory budget, `memory.rules_share_repository` (default 0.5), plus whatever
  the person's typed notes leave unused, so the notes a person saved themselves keep the rest. Capture
  from the repository follows in a later change.
