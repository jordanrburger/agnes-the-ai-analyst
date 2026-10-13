### Fixed
- **A closed issue report says so clearly.** The notice that replaces the
  comment box on a report support has closed is now an info alert with an
  icon, where it was one line of small grey text that measured 2.56:1 on the
  dark theme; the reporter gets a **Report a new problem** button in it, and
  `/admin/issues` keeps its own wording without the button. The panel's badge
  row also shows **Replies closed**, so the state is visible without scrolling
  the thread.
- **Side panels end with breathing room.** A side panel without a footer had
  no padding under its last block, so a report's comment box or closed notice
  sat on the panel's bottom edge; the panel body now ends with 16 px.
