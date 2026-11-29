### Fixed
- **Agents conversation says a run's problem once.** A run whose problem the note at the top
  already explains shows in the conversation as one quiet line (status, schedule, time) instead
  of repeating the same message, and a failed run's detail no longer states the failure three times.
- **Run headlines read as plain text.** A long run headline is shortened as plain text, so no
  stray Markdown markers show where it was cut, and run previews keep placeholders, file patterns
  and checklist marks as written.
