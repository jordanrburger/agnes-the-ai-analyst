### Changed
- **Codex reads the whole workspace instructions.** Codex stops reading project
  instructions at 32 KB and drops the rest without saying so. When a
  workspace's `AGENTS.md` comes within 8 KB of that, `agnes init --client
  codex` and `agnes update` now raise the limit for that workspace to 64 KB
  (`project_doc_max_bytes` in the workspace `.codex/config.toml`). A limit you
  set there yourself is left alone, `agnes init --remove-client codex` takes
  back only the value Agnes set, and `agnes doctor` measures against the limit
  that actually applies.
