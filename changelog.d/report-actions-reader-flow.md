### Added
- **A trusted page to run a report action.** `/artifacts/<id>/actions/<action id>` shows the pinned agent, the tools it may call with their fixed and allowed arguments, then the frozen task with each input's computed time, truncation and verification state. The reader prepares, confirms and watches the run on the same page, sees the one pending change with every argument in full, and answers Allow or Deny; the page tells "decision delivered" apart from "acted on", and the result link opens in a new tab only on a click.
- **`<agnes-action action="…">` for report authors.** A navigation-only button that opens the trusted page in a new tab. It carries no status and no numbers; `results="alias=<result id>"` optionally passes opaque result ids.
- **The reader gets an inbox notification when a report action ends**, linking the run page, once per outcome, and again if an `unknown` outcome is later found to have succeeded. Owners are not notified.

### Changed
- **Preparing a report action takes `expected_version`**; a republished report is refused with `409 action_version_changed` instead of preparing on a head the reader did not see. `GET /api/artifacts/{id}/actions` now lists each action's agent and policy tools, and a prepared input records its verification state.
