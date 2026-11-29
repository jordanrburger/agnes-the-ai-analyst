### Fixed
- **A report's history no longer says the reporter asked for a person when someone else did.** When a participant
  asks for a person on a report held for an automated answer, by a connector's `escalate` verdict or the **Ask for a
  person** button, the hold's outcome is `participant_asked` and the history reads "A participant asked for a
  person". The reporter's own request stays `reporter_asked`. Routing is unchanged.
