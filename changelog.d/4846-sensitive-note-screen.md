### Added
- **Admins can sweep automatically saved personal notes for sensitive topics.**
  `agnes admin memory notes screen --before <time>` (`POST
  /api/admin/memory/notes/screen`) walks the notes personal capture saved
  before that time, never notes a person typed, and counts what the term
  screens personal capture uses now match. It reports what labelling every
  note would cost; `--label` spends it, one category per note, and only a note
  the model labels sensitive is flagged. `--archive` (with `--label`) takes the
  flagged notes out of use (never erases them), audits one row per note with
  its category, and tells each owner once that they can restore them. The
  answer is counts by category and by owner, never a note's text. Behind the
  `personal_notes_sensitive_screen` rollout switch.
