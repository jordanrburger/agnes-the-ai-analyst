### Fixed
- **A chat step whose approval timed out, was denied or could not be answered
  shows a plain line** ("Waited for your OK; not done.") instead of the
  internal text written for the agent.

### Added
- **Ask again on a timed-out approval.** Behind `features.approval_ask_again`
  (off by default): an approval card nobody answered in time stays in the
  web chat as timed out, with **Ask again**, which asks the agent to request
  the action again on a fresh card. It survives a reload. The agent ends a
  web turn after a timeout without writing anything, keeps one short
  sentence on Slack and Teams, and retries only when the person asks.
