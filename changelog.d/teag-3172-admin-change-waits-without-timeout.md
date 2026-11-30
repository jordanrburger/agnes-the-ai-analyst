### Fixed
- **An admin change waiting for your OK is no longer lost after 90 seconds.** A change that
  waits for you on a card used to keep the agent's tool call open for up to four minutes, while
  the chat engine stops every tool call after 90 seconds: if you took longer, the agent saw a
  timeout, tried again and the card expired. Now the agent is told at once that the change waits
  for you and keeps checking for your answer; if it stops checking first, its next reply says
  whether you ran it. The same goes for the `agnes` command in the chat: a command that needs your
  answer stops at once and names the change, and `agnes chat admin-change wait` waits up to 50
  seconds (it was 100).
- **App cleanup and artifact handover continue after their card.** When the cleanup's preview
  waits for you on a card, run it and then `agnes admin apps gc --delete --from-preview <id>` (or
  the tool with `preview_request_id`): it deletes exactly what the approved preview found, and
  the delete asks on its own card. A bulk artifact handover from a chat stops at a batch that
  waits for you and continues where it left off when you run the command again.
