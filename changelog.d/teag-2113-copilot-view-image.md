### Fixed
- **On the Copilot engine, the assistant now sees the images you attach and
  the chart images of an artifact region you select.** Copilot sessions get a
  `view_image` tool limited to the conversation's files, and their prompts no
  longer point the agent at a Read tool it does not have. A model from another
  provider that cannot see images says so instead of answering without the
  picture. Part of the `copilot_conversations` rollout.
