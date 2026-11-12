### Fixed
- **Building an app in chat no longer stalls on an approval nobody can give.**
  The chat handed long tasks to a background run, which has no one to click
  Approve, so a step like creating a draft was refused. Work with steps that
  need your OK now stays in the conversation, where the approval card appears,
  and only read-only analysis goes to the background.
