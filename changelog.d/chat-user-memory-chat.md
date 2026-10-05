### Added
- **Web chat shows what the agent wants to remember, and you decide.** With
  `features.chat_user_memory` on, a proposal appears as one line under the
  answer: Save, Edit the text first, Dismiss, and Undo for each. A note that
  replaces an older one and a note the agent only observed say so. In mode
  `auto` the line reads "Remembered" with Remove. The line survives a reload.
- **Start a conversation without memory** from the notebook button beside the
  message box; the conversation then shows a "Memory off" label.
- `PATCH /api/v1/agents/{id}/memories/{mid}` accepts
  `{"action": "approve", "content": "…"}` to approve with edited text and
  `{"action": "revert"}` to take an active note back to pending.
  `agnes agent memory approve --content` and `agnes agent memory revert`
  are the CLI forms.
- The note line flags a note that reads like an instruction to the assistant,
  and asks you to check it before saving.
- A user guide page, "What the chat remembers about you".

### Changed
- On the `kai-agent` provider the `remember` tool no longer raises the generic
  approval card; the line under the answer is the approval.

### Fixed
- Switching the agent on an empty conversation after attaching a file, by
  paste, drop or the upload dialogs, no longer sends the message to a
  session that cannot see the file.
- An admin-registered passthrough MCP tool named like a built-in tool no
  longer overwrites that tool's input schema.
