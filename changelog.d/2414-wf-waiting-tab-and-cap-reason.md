### Fixed
- **Workflows: "Waiting for you" appears while the run is going.** When a run of the workflow reaches a
  question or an approval for you, the tab and its count show up on the workflow's page within seconds,
  without reopening the page. It refreshes only while a run is queued, running or waiting for an
  approval, and once more when a run ends.
- **Workflows: an agent step that hits the conversation limit waits and says why.** When the owner's
  limit of agent sessions at once was reached just as the step handed the agent its prompt, the step
  failed with an internal message ("user message … persisted but not delivered"). It now waits for a
  free session like any other step at the limit. When Agnes cannot confirm that the agent received the
  prompt for another reason, it says so and asks you to check the agent's conversation before starting
  it again, so paid work is not repeated.
