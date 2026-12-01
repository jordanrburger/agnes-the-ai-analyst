### Changed
- **A schedule set up with an agent in chat only saves when its runs can use the tools they need.**
  The agent names the tools the schedule's runs call; each is checked as a run nobody watches
  sees it, the ones that would ask are approved for the agent's unattended runs when the schedule
  is saved, and the card lists them. A tool that can never run unattended (sending email or Slack,
  a missing sign-in, no grant) stops the schedule with the reason, so it no longer fails on its
  first morning. Undo takes the approvals back. See
  [Creating agents from chat](/documentation/creating-agents-from-chat).

### Removed
- **The `chat_passthrough_read_only_autoallow` switch.** A connected-service tool an admin marked
  read-only now runs without an approval card on every instance, also in runs nobody watches.
  A `features.chat_passthrough_read_only_autoallow` key left in `instance.yaml` or the overlay is
  ignored and may be deleted.
