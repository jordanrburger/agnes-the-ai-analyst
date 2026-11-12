### Fixed
- **A blank or over-long chat message no longer wakes a paused conversation.** The empty-message and
  message-length refusals now run before a paused or cold conversation's sandbox is resumed or
  spawned, so a refused message costs no sandbox start. On the web chat socket such a refusal also
  counts against the per-socket refusal budget: after eight in a row within a minute the next one is
  answered `rate_limit`, where before every one reset the count.
