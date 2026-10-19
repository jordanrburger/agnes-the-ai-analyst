### Added
- **The macOS app's channel message box offers an @ menu.** Typing @ lists the
  channel's agent and the other members, narrowed by name or handle (capitals
  and accents do not matter); arrow keys and Return or Tab pick one, Esc
  closes it. Picking the agent asks it, picking a person mentions them.
- **The macOS channel header shows who is in the channel.** The agent and up
  to four member avatars with the head count; a click lists every member with
  their role and links to the channel's settings on the web.

### Changed
- **The macOS app's rail no longer jumps while it loads.** Agents, Channels
  and Chats keep their place from the first moment, with placeholder rows
  until each one's own data arrives; a section is left out only once it has
  loaded empty. The rail's loads now run side by side instead of one after
  another.
- **The macOS app shows that the agent is working.** Right after you send,
  the conversation shows "Working…" with the seconds since sending, then the
  step the agent is on, until its answer starts. Channels use the same
  indicator.
- **Return sends in the macOS app's message boxes.** In channels and in
  private chats, Return sends and Shift-Return starts a new line, as on the
  web; Return while an input method is still composing never sends.

### Fixed
- **Switching to another app no longer reloads the open channel in the macOS
  app.** The channel stays on screen and catches up when you come back; only
  leaving the channel drops it. Opening a channel is also faster: its details
  and team topics load together.
