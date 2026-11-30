### Changed
- **With Brain autopilot, a fact the chat remembers for everyone goes straight to the Brain.** The line
  under the answer no longer asks you to choose **Suggest for everyone** or **Save for me**: it reads
  **Sent to the Brain**, and Agnes checks the fact within a few minutes and either adds it for everyone or turns it down.
  What the agent tells you now matches: no "it is queued for review" and no "a reviewer approves it".
  If the fact disagrees with what the Brain says now, the agent says the people behind each version
  are asked to pick. `agnes memory notes suggest` and the `remember` tool say the same. Without
  autopilot nothing changes. See [Chat memory](/documentation/chat-memory).
- **A company decision settled by agreement names everyone who agreed.** It reads "decided by Jana
  and Petr, by agreement" instead of crediting whoever answered last, and the agent says "you" when a
  decision or a Brain fact names the person it is talking to.

### Fixed
- **With Brain autopilot, a fact you ask the chat to remember for everyone is no longer turned down for
  lack of your own words.** The fact now carries the message you wrote, so Agnes judges it against what
  you said instead of rejecting it as unsupported.
