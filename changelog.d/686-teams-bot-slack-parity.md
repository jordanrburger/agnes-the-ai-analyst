### Fixed
- **The Teams bot now behaves like the Slack bot in channels and personal chats.**
  - The "working on it" note in a channel stays until the answer replaces it.
  - Suggested-question buttons work in a channel. A click from someone else, or on an
    answer from an earlier conversation, is refused privately instead of being asked.
  - Approval and question messages say what needs approving or answering, and say how
    it was decided.
  - In a channel or a group chat, the tool-call budget message asks for a mention with
    `continue`, because a plain reply does not reach the bot.
  - Limit notices are no longer repeated in the conversation.
  - `stop` stops the running answer.
  - Files the agent creates arrive as download links in a personal chat.
  - Text answers link to the web chat.
