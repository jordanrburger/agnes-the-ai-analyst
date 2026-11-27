### Fixed
- **Asking the default assistant in chat for a recurring task now sets it up
  there.** "Send me the actual ARR every morning" in a new chat used to be
  refused with "A default agent cannot have schedules", and the assistant
  worked around it by creating a separate agent. The assistant now proposes
  the schedule on itself, you confirm it on the card, and each run appears as
  a run card in the chat where you asked for it (a new chat named after the
  schedule if that chat was deleted). This works where chat
  background runs are available; elsewhere the default assistant still cannot
  take a schedule from chat. See
  [Agents](/documentation/agents).
