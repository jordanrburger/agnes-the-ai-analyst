### Added
- **Write and edit a workflow's definition by hand in the web.** The Definition
  tab has **Edit** for anyone who can save versions: a YAML editor that checks
  the definition as you type, lists each problem under the editor with its line,
  shows the changes since the version you started from, and saves with **Save as
  a new version**. Saving never activates: a note says which version still runs
  and offers **Check readiness** and **Activate**. If someone saved a newer
  version meanwhile, nothing is overwritten and your text stays. **New workflow**
  gains **Write it yourself**, which creates version 1 from YAML in
  the same editor. Part of agentic workflows (`agent_workflows`). See
  [Workflows](/documentation/workflows).
