### Fixed
- **Chat approval cards for artifact actions now say in plain words what will
  happen.** Sharing, unsharing, moving to the trash, deleting permanently,
  changing settings, setting a link password, pinning a version, sending
  updates to another service, watch channels, decisions, access requests,
  design systems and every other artifact tool that asks for approval used to
  show the tool's raw name and a block of JSON. The card now leads with one
  sentence ("Agnes wants to **share** *Q3 board deck* with dana@example.com as
  Editor."), lists each setting the call changes as a labelled line, names
  people, decisions and addresses instead of ids where the session may see
  them, warns before an irreversible, public-making or data-leaving change,
  says up front when the call will fail even if allowed, and keeps the raw
  arguments behind "Technical details". The artifact's title and link are
  resolved on the server for the session's own access, never taken from the
  model's arguments. The agent builder's preview pane draws the same card.
  Comment, reply and new-version cards are unchanged.
- **A link password no longer appears in clear text in chat.** The approval
  card, the tool step above it, the card replayed after a reconnect, the saved
  conversation and the Slack approval nudge show it as "(hidden)".
