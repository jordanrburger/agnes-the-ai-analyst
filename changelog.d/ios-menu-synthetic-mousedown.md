### Fixed
- **Menus stay open after a tap on iPhone, also in chat.** After a tap, iPhone Safari also sends a mouse press, and it
  moved focus out of the menu that had just opened, so the menu closed again. A message's ⋯ menu in chat closed this
  way (its scroll area takes focus). The menu now ignores that press.
