### Added
- **A workflow can tell a person something without waiting for an answer.** A
  person step with `answer: none` (in the step's panel: **Answer**, *No answer,
  only a message*) sends its text to the person's Inbox and the run goes on at
  once. The person reads the whole message on a page of its own, even when the
  workflow is not shared with them. Until now the only way to reach someone's
  Inbox was a question, so a workflow that only reported a daily status waited
  for an answer and failed when nobody gave one. See
  /documentation/workflows.
