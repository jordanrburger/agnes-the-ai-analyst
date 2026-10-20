### Added
- **The chat can look up what you said in an earlier conversation.** When your Memory Notes do
  not answer a question about an earlier chat, the assistant searches your own earlier plain web
  chats by keyword (BM25) and quotes the best-matching turns with their date. Never another
  person's conversation, a shared, Slack, channel or agent conversation, one started without
  memory or archived, or anything an admin reaches by viewing Agnes as you. It runs only in your
  own plain web chat and with your own token, and a conversation that became private is searched
  only from another private one. It follows your
  memory settings and reads the conversations Agnes already keeps, with no new store. REST
  `GET /api/me/conversations/search`, CLI `agnes memory search-conversations`, MCP
  `past_conversations_search`; see *What the chat remembers about you* in the documentation.
