### Fixed
- **An unanswered question no longer turns into a guess.** When nobody answers
  the agent's `AskUserQuestion` card in time, cloud chat now stops the turn and
  says so ("no answer provided — reply, or type `continue`, and it picks up from
  here") instead of telling the model to "continue with your best judgment". A
  five-minute coffee break could previously return to a session's worth of work
  built on invented answers. An unanswered approval keeps the gentler treatment —
  the first one denies with the same stop-shaped wording, two in a row end the
  turn. Both runtimes (in-sandbox runner and the `kai-agent` engine provider)
  behave identically, and the transcript says what happened in plain words
  rather than the generic "that took too long, try a narrower question" —
  the question was fine, the reader was away. See `docs/cloud-chat.md`.

### Changed
- **Question cards now wait 30 minutes, not 5.** `chat.question_timeout_seconds`
  (default `1800`) is its own knob, split out of `chat.approval_timeout_seconds`:
  an approval holds a tool call trying to change something, so a short window and
  a deny is the safe end of it, while a question holds a call whose whole purpose
  is to wait for the person — and five minutes was not long enough to type a
  free-text answer. Operators who set `chat.approval_timeout_seconds` expecting
  it to govern question cards should set the new key instead.
