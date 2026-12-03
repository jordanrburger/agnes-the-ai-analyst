### Changed
- **An approval or question a conversation asks for no longer lands in your
  Inbox while you're sitting in that conversation.** It waits 5 minutes
  (`IN_CHAT_INBOX_DELAY_S` in `app/chat/card_inbox.py`), but always reaches the
  Inbox at least a minute before it expires, so a standard 5-minute approval
  shows after 4; answer it in the conversation in that time and it never
  reaches the Inbox. Leave the
  conversation (close the tab or go elsewhere) and it shows in Needs you about
  10 seconds later, so a page reload doesn't count as leaving. Answering in
  either place still clears it in both. A card raised while you're not in the
  conversation shows after the same few seconds as before.
