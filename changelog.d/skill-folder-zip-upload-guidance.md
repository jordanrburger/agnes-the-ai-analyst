### Fixed
- **The Builder no longer sends a skill folder to the plugin flow.** A skill
  that ships supporting files beside `SKILL.md` is uploaded as a `.zip` on the
  upload page (`/store/new`) with the type Skill, and needs no `plugin.json`.
  Dropping such a `.zip` on the Builder's skill type used to answer "switch the
  type to Plugin", and the plugin flow then refused it with the raw code
  `zip_missing_claude_plugin_json`. The skill type now names the upload page
  (in the refusal and as a link in its upload panel), the Builder shows a
  sentence for every bundle rejection (`zip_invalid`, `zip_unsafe_path`,
  `zip_missing_claude_plugin_json`, `zip_multiple_plugins`,
  `plugin_json_invalid`), and the upload page's own message tells the author of
  a skill folder to switch the type to Skill. The user guide's *Skills and
  plugins* page describes the skill-folder upload.
