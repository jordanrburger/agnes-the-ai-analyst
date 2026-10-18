### Added
- **Repeated open knowledge questions are tracked across prompt versions and Conversation Topics.**
  An open knowledge question now keeps its history when the signals prompt changes: each
  conversation counts once, at the newest prompt version that read it, and older history never
  reopens a decided question. Each question lists the Conversation Topics it recurs in and the
  questions that paraphrase it (same Topic, overlapping wording). A new admin read,
  `GET /api/memory/open-questions/{question_id}` (`agnes admin memory questions show <id>`),
  returns one question with its 200 most recent conversations and its paraphrase group's counts.
