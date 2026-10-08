### Fixed
- **A one-shot API run on the kai-agent engine no longer leaves its sandbox
  paused for two weeks.** When Agnes pauses, kills or destroys an API session (an
  agent run, a schedule, `agnes chat <slug>`), it asks the engine to end that
  chat's sandbox (`DELETE /api/chat/{id}/sandbox`) and release its storage. A
  later turn on the session builds a fresh sandbox from the engine's
  transcript. Web, Slack and Teams sessions keep their paused sandbox. Needs a
  kai-agent engine with the close route; an older engine answers 404 and the
  sandbox ages out as before. See `docs/cloud-chat.md` → *Session lifecycle*.
