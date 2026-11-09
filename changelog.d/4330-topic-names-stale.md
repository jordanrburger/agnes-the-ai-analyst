### Fixed
- **Conversation Topics get named again when one proposes a new Category.** The naming job crashed while recording
  that change, which rolled back the name and stopped every smaller Topic in the same run.
- **Conversation Topic descriptions no longer contain stray model output.** Naming calls no longer ask for a Category
  when they have nowhere to put it, output is validated, and each naming run cleans stored descriptions with no AI call, recorded as a new `description_changed` event rather than a rename.

### Added
- **Recheck Conversation Topic names against their conversations.** Behind the `session_topic_name_fit_check` switch,
  off by default: after each refit, up to 5 Topics whose name no longer matches their conversations are asked
  whether the name still fits, and renamed when it does not. Every rename is a taxonomy event; pinned names never change.
