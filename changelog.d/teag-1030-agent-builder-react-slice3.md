### Changed
- The staged React agent builder (`/agents/build`, not yet served) now has the builder conversation: turns on the chat engine with a one-shot fallback, the turn card with diff and Undo, file and screenshot attachments, starters, conversation restore and template prefill. The agent builder's turn and engine-reply endpoints now declare their response shape. (TEAG-1030)
