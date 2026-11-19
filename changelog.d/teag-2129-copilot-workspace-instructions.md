### Changed
- **A chat on the Copilot engine now follows the workspace's instructions and settings
  the way a chat on Claude Code does.** `CLAUDE.md` files pull in the files they name
  with `@path`, a rule in `.claude/rules/` with `paths:` joins the conversation the
  first time the agent touches a matching file, and a `CLAUDE.md` in a subfolder joins
  when the agent works there. The servers in the workspace's `.mcp.json` start in the
  session, and each of their tool calls asks for approval first. Hooks in
  `.claude/settings.json` run, and a turn that runs out of context is reported as such.
  `.claude/CLAUDE.local.md`, which Claude Code never loads, is no longer read on Copilot
  either. Part of the `copilot_conversations` rollout.
