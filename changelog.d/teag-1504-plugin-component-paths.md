### Fixed
- **A plugin whose manifest names a folder for its agents installs again.** Current Claude Code
  refuses a `plugin.json` whose `agents` names a folder (or whose `hooks` names a folder), so
  `agnes update` failed its marketplace step for everyone subscribed to such a plugin. The served
  manifest now lists the agent files in that folder (and points `hooks` at the folder's
  `hooks.json`), so existing plugins install without a re-upload. The Store refuses new uploads
  with that shape and says what to change, and when a plugin still fails to install, `agnes update`
  prints the `agnes marketplace remove` command that drops it from your stack.
