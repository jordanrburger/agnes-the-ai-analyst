### Fixed
- **The Account menu has an accessible name and a valid theme choice for screen
  readers.** The menu is announced with the name of the account button, and the
  Light, Dark and System choices are exposed as radio menu items in a "Theme"
  group, which clears the critical `aria-required-children` accessibility finding.
  The keyboard behaviour is unchanged.
