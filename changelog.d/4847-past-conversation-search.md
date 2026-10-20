### Added
- **The chat can look up what you said in an earlier conversation.** When your Memory Notes do
  not answer a question about an earlier chat, the assistant searches your own earlier web chat
  conversations by keyword (BM25) and quotes the best-matching turns with their date. Only
  conversations you typed in are searched, never another person's, a Slack or channel
  conversation, a conversation started without memory or archived, or anything an admin reaches
  by viewing Agnes as you. It runs only in your own plain chats and with your own token: not
  in a shared conversation, a channel or Slack thread, or a conversation with an agent, and a
  conversation that became private is searched only from another private one. It follows your
  memory settings and reads the conversations Agnes already keeps, with no new store. REST
  `GET /api/me/conversations/search`, CLI `agnes memory search-conversations`, MCP
  `past_conversations_search`; see *What the chat remembers about you* in the documentation.
