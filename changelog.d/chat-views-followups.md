### Fixed
- **Interactive views render at full width again.** Answer text now sits in a chat bubble, and a view inside the
  text was squeezed into that bubble, so tables fell back to phone cards on desktop. The prose stays in the bubble
  and each view renders beside it at full width, while it streams in too.
- **A choice or a sent action in a chat view shows as done on any device.** "Chosen" and "Sent" now come from the
  conversation, not only from this browser, and "Chosen" follows the latest choice when you change your mind.
- **A message sent from a view carries what is selected at that moment.** It used to describe the selection from
  before the click, so changing a choice could send "picked" the old option; a choice no longer repeats itself as
  context.
- **A query's key number no longer repeats next to a view that already shows it.**
- **Spacing in views is consistent.** List rows keep their left padding (the icon no longer touches the row's
  edge), a table's column headers line up with their values, the picked option in a comparison on a phone keeps
  its content aligned with the others (its marker sits in the gutter), a one-row table on a phone has no Sort by
  control, and when the figures don't fill the last row of their grid, the last one stretches to fill it.
- **Summary-card answers use the same chat bubble as other answers**, with any view beside it at full width, and the
  card's change chip shows its arrow once.
- **A table with three columns or fewer stays a table on a phone** instead of turning into long cards.
