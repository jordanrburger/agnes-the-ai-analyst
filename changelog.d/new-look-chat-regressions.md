### Fixed

- The rail's notification badge goes grey again once you have seen what it counts, so a new item still stands out from ones you already looked at.
- A connection too new to have a user count says "Be one of the first to try it" again instead of showing nothing.
- A CSV, Parquet or Excel file attached in chat can be saved as a queryable table again, with its table name, right on the file's chip. If the file can't be registered, a notice says so and the file stays attached.
- The chat "+" menu again lists the image and document types the server accepts, says that files stay in the conversation, and shows the server's real upload limits.
- `GET /api/chat/sessions` lists every conversation again. Showing only the newest of several chats that asked the same single question is now opt-in with `?collapse=1`, which the web sidebar sends; `agnes chat sessions` and other API callers see them all.
- An agent run watched from another server now reports the failed turn's own error (for example a reached budget) instead of a generic "interrupted".
