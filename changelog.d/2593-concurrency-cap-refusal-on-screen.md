### Fixed
- **A conversation refused by the per-user cap now says so on screen, with the
  numbers.** Sending from the chat landing while at `chat.concurrency_per_user`
  showed "Agnes couldn't be reached just now" — an outage sentence for a server
  that had answered immediately with a precise, structured refusal, whose real
  reason ("3 conversations running, cap of 3") reached only the browser console.
  The landing now names the cause: how many conversations are running, what the
  limit is, that deleting one from the sidebar frees a slot, and — resolved from
  the rail beside it — which conversations are holding the slots. It renders as a
  caution rather than in the same red as a crashed runner, since a cap is the
  reader's own to clear. `POST /api/chat/sessions` carries `open`, `cap` and
  `sessions` alongside the unchanged `kind`/`hint`, and every other refusal the
  server explains (a budget, a throttle, an upstream quota) now reaches the same
  landing through the shared copy in `chat_errors.js` instead of the one outage
  sentence; a failure nobody explained still gets that sentence and its retry.
