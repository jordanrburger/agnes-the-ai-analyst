### Added
- **Marketplace plugin hooks run in Copilot chat.** With `chat.harness: copilot`
  a plugin's `PreToolUse`, `PostToolUse`, `PostToolUseFailure`,
  `UserPromptSubmit` and `SessionStart` hooks now run, with the same input,
  matchers and exit codes as on the Claude Code engine. A hook can block a
  tool call or add context, but it cannot approve one: a call that needs
  approval still shows the approval card. Hooks for other events are skipped
  and named in the server log and the `chat.harness` hint. Behind the
  `copilot_conversations` rollout switch.
