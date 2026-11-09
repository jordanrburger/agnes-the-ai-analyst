### Added
- **A thumbs-down asks what was wrong, behind the `quick_choices` switch.** With it on, the web chat opens a "What was
  wrong?" card after a thumbs-down: tick up to four reasons with the number keys (wrong number, wrong data, misread
  question, hard to read), add a comment, and optionally report the answer to the admins. **Send and fix the answer**
  (Enter) also asks the agent to redo it in a new turn; **Send** only records it. The feedback endpoint takes the
  reasons as `reasons`, stored with the thumbs on `chat_message_feedback`.
