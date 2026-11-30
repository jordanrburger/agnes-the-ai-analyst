### Fixed
- **An admin change waiting for your OK is no longer lost after 90 seconds.** A change that
  waits for you on a card used to keep the agent's tool call open for up to four minutes, while
  the chat engine stops every tool call after 90 seconds: if you took longer, the agent saw a
  timeout, tried again and the card expired. Now the agent is told at once that the change waits
  for you and keeps checking for your answer; if it stops checking first, its next reply says
  whether you ran it. The same goes for the `agnes` command in the chat: a command that needs your
  answer stops at once and names the change, and `agnes chat admin-change wait` waits up to 50
  seconds (it was 100).
