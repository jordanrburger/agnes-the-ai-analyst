### Fixed
- **A workflow phone call now lets the person speak first.** The agent listens for a few seconds, asks "Can you hear me?"
  only when the line is silent, gives its opening, which ends by asking whether now is a good time, and waits for the
  answer; a person who says it is not a good time or refuses ends the call and the result is the new outcome
  `declined` (with `reason` `not_now` or `refused`). In Czech the agent speaks about itself in the gender of its
  voice, the voice is part of what the approver approves, and the agent no longer repeats every answer back. Behind
  the existing `workflow_phone_calls` switch; see the Phone calls section of `docs/workflows.md`.
