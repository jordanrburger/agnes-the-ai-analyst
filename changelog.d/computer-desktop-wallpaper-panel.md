### Added
- **A Computer's screen is no longer black while nothing is open.** Every screen shows a background with a
  monitor glyph and the instance's brand ("<brand> Computer", or "Computer" when the computer has none), and
  the owner's screen has a bar at the bottom with the open windows and a clock. The brand comes from
  `instance.brand` when a computer is created or reset. The host rebuilds the computer image on its next
  upgrade tick; an existing computer gets the new desktop after **Reset**.
