### Changed
- **Warnings read as amber, not brown.** Warning text across the app is a
  warmer, more orange amber (`#b45309`, 5.0:1 on white) instead of the olive
  `#a16207` most people read as brown. Warning icons and status dots use a
  brighter amber (new `--ds-accent-warn-icon`, `#d47206`, 3.2:1 or better on
  white and on the warning tint), and a warning note no longer draws a border
  around its tint. A warning note without a heading now leads with the same
  warning icon a headed one has.

### Fixed
- **Toolbar and row buttons are easy to tap on a phone.** On touch screens,
  every design-system button in a React page, the Filter and Display buttons,
  ⋯ menus, row actions, a note's action link, group headings and filter chips
  get an invisible 44 px tap area. Filter menu rows grow to 44 px on touch.
  Nothing changes size on a desktop with a mouse.
- **The Filter icon button is square again.** The icon-only Filter (and "Add
  filter" with filters applied) was 32 × 18 px; it and the icon-only Display
  button are now the design system's 32 × 32 icon button.
- **Screen readers no longer announce "Filter 0".** With nothing applied the
  Filter button is just "Filter"; with filters applied it reads "Filter, 2
  applied", on React pages and on the classic list pages (Library, Chats,
  Access, Agents admin, Definitions) alike. List group headings read "Ready, 4"
  without a stray space.
- **The agent picker in /chat works from the keyboard.** Arrow Down on the
  agent name opens the list and moves into it; Arrow Up and Down, Home and End
  move between agents, typing a letter jumps to the next agent with that name,
  Enter or Space picks, Escape closes and returns to the agent name, and Tab
  leaves the list.
- **Row action links are plain links.** A row action that goes to a page no
  longer carries `type="button"` on its link.
