### Fixed
- **A Copilot conversation with a model picked in the composer answers again.**
  Its first message waited two minutes and ended "Not answered" because the
  conversation's prepared runner was never swapped for one that runs the chosen
  model; it is now replaced before the message is delivered.
- **A conversation on a computer recovers after its runner stops.** A restarted
  runner no longer reads the agnes CLI and the conversation history left behind
  by the previous one, several conversations on one computer no longer reinstall
  the CLI over each other, and a runner that stops while it starts is noticed
  and restarted, or the person is told it could not start, instead of every
  later message waiting two minutes.
- **"Not answered" offers Send again**, which sends the unanswered message again.
