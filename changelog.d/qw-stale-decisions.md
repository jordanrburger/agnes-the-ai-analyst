### Fixed
- **Approving from an open Approve dialog no longer overwrites a colleague's saved
  wording.** The approval carries the wording it shows (`expected_statement`,
  `expected_title`); when the statement changed meanwhile it answers
  `409 statement_changed`, and the dialog keeps your note and shows the latest
  wording next to yours. A refetch no longer resets the dialog.
- **A conflict or update whose item was retired can still be resolved.** The proposal
  page says the item was retired and offers **Add as a new item** (`as_new_item` on
  the API, `--as-new-item` on `agnes admin memory proposals approve`), a retire
  proposal whose item is already retired closes as approved, and retiring an item
  lists its open proposals and closes the ones that asked to retire it.
