### Fixed
- **A computer no longer stays busy after the app restarts.** A conversation that was running on a
  computer while the app restarted could be left running there with nothing holding it, so the
  computer refused Reset, Hibernate and Remove and never went to sleep on its own. Agnes now pauses
  such a conversation; it continues when it gets the next message.
