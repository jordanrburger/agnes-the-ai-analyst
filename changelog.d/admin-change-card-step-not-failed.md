### Fixed
- **An admin change waiting on its card no longer shows as a failed step.** When a chat asks you to
  OK an admin change, the step that handed it to the card used to read "1 didn't work", show the
  raw error under it and end with "Some of these steps didn't work". Now the card alone says what
  happens. When another step of the same answer does fail, the summary counts only that one and
  names the card step "Asked for your OK".
