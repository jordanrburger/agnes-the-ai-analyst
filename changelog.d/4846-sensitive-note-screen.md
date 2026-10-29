### Added
- **Admins can sweep automatically saved personal notes for sensitive topics.**
  `agnes admin memory notes screen --before <time>` (`POST
  /api/admin/memory/notes/screen`) walks the notes personal capture saved
  before that time, never notes a person typed, and runs the term screens
  personal capture uses now. It reports how many notes are left for a model
  to label and the estimated cost; `--label` spends it, one category per note.
  `--archive` takes the flagged notes out of use (never erases them), audits
  one row per note with its category, and tells each owner once that they can
  restore them. The answer is counts by category and by owner, never a note's
  text. Behind the `personal_notes_sensitive_screen` rollout switch.
