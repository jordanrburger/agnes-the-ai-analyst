### Changed
- **The chat's wait indicator says what the wait is for.** Beside the three
  dots there is now one muted word: `Thinking…`, or — on the `kai-agent`
  provider — the generic label of the tool the agent has started calling
  (`Running a command…`), shown until the call's arguments arrive and its card
  takes over with its own, possibly more specific, headline.
  The word fades in only when the wait outlasts about a second, is swapped in
  place, and leaves nothing in the transcript; the model's reasoning is never
  shown. A text bubble followed by a long tool call no longer keeps its caret
  blinking at the end of a finished sentence while the arguments are written.
  Mechanism: the engine's `tool-input-start` event, dropped until now, is
  relayed as an `activity` frame naming the tool (no arguments), replayed to
  a socket that reconnects while the call is being written; clients that do
  not know the frame ignore it.

### Internal
- The kai-agent stub engine announces every tool call (`tool-input-start`)
  before its arguments, as the real engine does, and gains a `composing`
  scenario that puts a wait between the two
  (`docs/kai-agent-local-dev.md`).
