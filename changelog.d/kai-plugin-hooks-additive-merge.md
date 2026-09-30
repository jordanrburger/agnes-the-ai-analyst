### Fixed
- **A marketplace plugin's hook no longer switches off the workspace's safety
  hook or another plugin's hooks under `chat.provider: kai-agent`.** Plugin
  hooks were merged into the workspace's `.claude/settings.json` one event at a
  time, last one wins: a plugin shipping any `PreToolUse` hook replaced the
  template's own `PreToolUse` list, so the bundled `pre_tool_use.py` was
  delivered but never called, and two plugins hooking the same event left only
  the second one's. Hooks are now appended per event (the template's first,
  then each plugin's). A hook that needs `${CLAUDE_PLUGIN_ROOT}` is still
  dropped, but alone: it used to take every other hook the plugin declared
  under the same event with it. A plugin whose `hooks/hooks.json` or
  `.mcp.json` is not a JSON object now loses only that file instead of the
  caller's whole marketplace content. See `docs/cloud-chat.md` →
  *Marketplace plugins in a chat session*.
