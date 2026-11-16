### Fixed
- **Searching the audit log for an action such as `agent.create` now finds it.** The free-text search also matches the action and the resource, not only the parameters.
- **A settings change of a deleted or missing agent no longer offers Undo.**
- **A change to an agent's routines describes the schedule in words, with the owner's local time.** Where the owner's clocks change during the year, the UTC time comes first and the local time is marked as holding until the clocks change; where local time cannot be stated exactly, only UTC is shown.
- **The setup questions follow the language of the agent's own greeting and job**, and the owner's profile language only when those say nothing.
