### Fixed
- **Searching the audit log for an action such as `agent.create` now finds it.** The free-text search also matches the action and the resource, not only the parameters.
- **A settings change of a deleted or missing agent no longer offers Undo.**
- **A change to an agent's routines shows the schedule in the owner's time zone, in words**, and falls back to the UTC description when the schedule cannot be written exactly in local time.
- **The setup questions follow the language of the agent's own greeting and job**, and the owner's profile language only when those say nothing.
