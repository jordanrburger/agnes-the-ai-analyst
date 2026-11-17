### Added
- **Marketplace plugin commands run in chats on the Copilot engine.** The chat
  `/` menu offers each command from a person's stack under the same name as on
  the Claude engine (`/<plugin>:<command>`), and picking one with arguments
  runs it with those arguments substituted as Claude Code does (`$ARGUMENTS`,
  `$0`, `$1`, …). A command's `allowed-tools` does not pre-approve anything
  there: its tool calls go through the same approvals as any other turn. Part
  of the `copilot_conversations` rollout; see
  [Skills and plugins](/documentation/skills-and-plugins).
