### Added
- **Issue Connectors have an admin page.** Admin › Content › Issue Connectors lists each connector with its status, settings and feed health, marks one that has not read its feed for 15 minutes as **Feed stalled**, creates a connector, rotates its token (shown once, with a copy button) and edits its settings, where a paused connector offers **Resume filing**; **Resync** has a connector read its feed over from the start. Creating a connector or rotating its token only worked from a signed-in browser, so the CLI's `create` and `rotate-token` now point at this page when they are refused.

### Fixed
- **A menu that explains its items fits a phone.** A disabled item's reason wraps inside the menu, and the menu keeps clear of the screen edge.
- **Long names and second lines in list rows can wrap.** A list that asks for more than one line now gets them in its table rows, not only in its cards.
