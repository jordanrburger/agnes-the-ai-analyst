### Added
- **Reloading a chat mid-answer now keeps showing that the answer may still be running.** The page asks the server for the conversation's state until the live connection is back, loads the answer by itself when it lands, and pauses while the tab is hidden. The indicator is best effort: an expired or contradicted signal reads "may still be running" or "cannot confirm", never "finished". `GET /api/chat/sessions/{chat_id}/status` returns `{state, last_assistant_message_id}`, and the session ticket gains `turn_status` next to the existing `turn_in_flight`.

### Fixed
- **A chat on a replica that hosts no sessions no longer looks idle while another replica is answering**, and an idle status left over from an earlier turn no longer hides a newer unanswered question from the artifact companion's "open in full chat" check.
