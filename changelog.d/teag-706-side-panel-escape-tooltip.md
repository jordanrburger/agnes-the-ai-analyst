### Fixed
- **A side panel closes on the first Escape while one of its buttons has
  keyboard focus.** Focusing a button with a tooltip (More actions, Open,
  icon buttons) showed the tooltip, and the tooltip took the first Escape,
  so the Library item preview and every other side panel with an action bar
  needed two. Escape now closes the tooltip and the panel together, docked or
  overlaid; with a menu open it still closes only the menu, and a panel
  holding a dialog still stays open.
