### Changed
- **The default budget of a Copilot background run is now USD 1.00** (`chat.copilot.background_run_budget_usd`,
  was USD 0.25). The first model call of a background run on Claude Opus 5.5 already costs about USD 0.26, so
  with the old default every run stopped with its budget used up before it did any work. An instance that sets
  its own value keeps it. When a background run without an agent run budget runs out of money, its fix now says
  to ask an admin to raise the spending limits for background runs in Instance settings, instead of pointing to
  an agent run budget the agent does not have.

### Fixed
- **Cancelling a plan on the Copilot harness ends plan mode.** Cancelling the plan card (**Cancel the plan**
  or **Esc**) used to leave the conversation in plan mode for good, so the agent then refused background runs
  and said it could not leave plan mode. The agent now learns that the plan was cancelled, does not carry it
  out, and is no longer planning. **Change the plan** still keeps it planning so it can revise the plan.
  Copilot behaviour is inside the `copilot_conversations` rollout.
