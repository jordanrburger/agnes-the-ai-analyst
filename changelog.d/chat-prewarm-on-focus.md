### Added
- **The chat composer now pre-warms its sandbox while you type, instead of after you
  hit send.** On the `kai-agent` provider most of the wait before a first answer is
  work that does not depend on the question — a container start, the workspace
  materialization, the agent process booting and connecting its MCP servers — and
  measured on a dev instance it was the difference between a turn that spawned a
  sandbox (970–5191 ms to its first frame, plus seconds more inside the sandbox) and
  one that reconnected to a process already running (530–646 ms, no boot at all).
  Focusing the message box now fires `POST /api/chat/sessions/{id}/prepare`, which
  asks the engine to do that work up front (`docs/cloud-chat.md` → *Pre-warm*).
  The pre-warm is speculative and deliberately inconsequential: the dedupe lives on
  the server, so clicking in and out of the box costs one pre-warm per session per
  30 s rather than one container per click; an engine build without the route, a
  provider that cannot pre-warm and a pre-warm that simply fails all answer
  `{"started": false}` and leave the next message to pay exactly what it pays today.
  Nothing about a turn changes — the first message still takes the same path, it just
  more often finds a sandbox already holding an initialized agent process.
