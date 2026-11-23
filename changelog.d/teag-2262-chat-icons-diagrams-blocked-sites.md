### Added
- **A diagram in a chat answer opens full screen, with zoom.** With the
  `diagram_full_screen` switch on, a diagram or chart's toolbar in a chat
  answer, and a diagram on a guide page, offer **Open full screen**: the
  diagram fills the screen, fitted to it, with **Zoom in**, **Zoom out** and
  **Fit to view**, dragging to move it and Ctrl or ⌘ with the scroll wheel to
  zoom. See [Chats](/documentation/chats).
- **A site the computer's browser refuses comes with a link to allow it.** With
  the `computer_site_link` switch on, when an agent's browser is refused a site
  that is not among the computer's allowed sites, the agent gives you a link
  that opens **Add an allowed site** with the site filled in; you add it with
  one click, and agents still cannot change the list. See
  [Your computer](/documentation/computers).

### Fixed
- **An icon the agent writes without its closing backtick shows as the icon.** A
  heading such as `` `icon:list-checks** Co zbývá `` printed the raw marker in
  the web chat; the answer now draws the icon and keeps the bold the agent
  meant. Code blocks keep the text as written.
