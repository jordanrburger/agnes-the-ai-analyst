### Changed
- **The composer's + menu is short and scannable.** Each item is one line with an icon, in two groups: what you
  add to this message (Upload files, From another chat, Artifact) and what you set up (Spreadsheet to query; Skill,
  agent or plugin; Connections). Upload files opens the file picker directly and sorts data files from images and
  documents the same way dropping a file in the box does, replacing the separate Data file and Image / Document
  items. Home's ask bar shows the same menu, without Connections. Spreadsheet to query opens the table dialog with **Save as queryable
  table** already ticked.

### Fixed
- **"Something else" in a question card is one more option row.** It has the same box, number and selected state as
  the other options, and you type straight into the row. Typing selects it; picking another option clears it.
- **A question card in chat shows every option.** The waiting-for-your-answer area above the composer was capped at
  45% of the window, so a question with four described options hid the last one behind its own scrollbar on a
  laptop screen. It now grows to fit the question and only scrolls on short windows.
- **Typing your own answer clears the option you picked before.** The answer that went out was already right, but
  the radio still looked selected. The same stale selection affected single-choice filters and settings when they
  were cleared.
- **The question card's focus ring follows its rounded corners** instead of showing as purple slivers at the top
  corners.
