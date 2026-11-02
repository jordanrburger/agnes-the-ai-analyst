### Changed
- **A greyed-out button now says why.** Hovering or focusing a disabled action shows
  what is missing ("Enter a group name.", "Pick at least one group.", "Nothing to undo.",
  "Session analysis is off") across the React pages, instead of leaving you to guess
  whether you lack access, something is running or a field is empty. New UX principle
  `disabled-says-why` (`docs/ux-principles/disabled-says-why.md`), held by a guard in
  `web/src/patterns/ux-disabled-says-why.test.ts`.
