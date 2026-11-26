### Changed
- **Every agent now talks like a colleague texting, on every surface.** The workspace prompt and the
  instructions of every agent with its own persona carry one "How to talk" section: a short line
  before the work, a short update only when something worth saying turns up, a plain-words
  description on every step, and a short answer last (about 60 words) with the card, view or chart
  under it. Where a reply is delivered as one message (Slack, Teams, email, `agnes ask`, the agent
  API, Tools only runs, team channels) the agent writes only the answer. An instance with its own
  saved workspace prompt gets the section appended, and a saved prompt that still names the retired
  switches keeps rendering. The web chat always shows each message as a bubble that arrives whole and one
  status line in the agent's words while it works. An agent's tone can still be set per agent.

### Removed
- **The `features.texting_style` and `features.short_answers` switches.** Their behavior is merged
  into the one "How to talk" section above and is always on. A value left in `instance.yaml` is
  ignored. `features.inline_agent_output` now only changes the Agents page side panel.
