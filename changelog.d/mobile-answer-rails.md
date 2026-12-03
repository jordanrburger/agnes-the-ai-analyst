### Changed
- **Answers to messages sent from the iPhone fit one phone screen.** The number or verdict comes
  first in one or two sentences, with at most one chart, a table cut to its top three rows, at most
  three suggested actions, and the source and age of the data; a long answer goes into an artifact
  with a short summary and the link. Only that message's answer changes: the conversation, its
  agent and its notifications stay as they are, and messages sent from the web in the same
  conversation are answered as before. The chat stream's `user_msg` frame and
  `POST /api/v1/sessions/{id}/messages` take an optional `presentation: "mobile"`; other values are
  ignored. See [The iPhone app](/documentation/iphone-app).
