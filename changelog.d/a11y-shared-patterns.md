### Changed
- **Warning notes read as amber, not brown.** A warning note's text is now the
  normal text colour, with an amber warning icon in front of it, on its amber
  tint without a border. Before, the whole sentence was a dark amber that most
  people read as brown: any amber dark enough to pass 4.5:1 for text on white
  looks brown, so the colour now sits on the icon instead (new
  `--ds-accent-warn-icon` token, 3.2:1 or better on white and on the tint).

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
  applied". List group headings read "Ready, 4" without a stray space.
- **The agent picker in /chat works from the keyboard.** Arrow Down on the
  agent name opens the list and moves into it; Arrow Up and Down, Home and End
  move between agents, typing a letter jumps to the next agent with that name,
  Enter or Space picks, Escape closes and returns to the agent name, and Tab
  leaves the list.
- **Row action links are plain links.** A row action that goes to a page no
  longer carries `type="button"` on its link.
