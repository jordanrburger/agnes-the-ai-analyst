### Fixed
- **Chat approval cards for artifact actions now say in plain words what will
  happen.** Sharing, unsharing, moving to the trash, deleting permanently,
  changing settings, setting a link password, pinning a version, webhooks,
  watch channels, decisions, design systems and every other artifact tool that
  asks for approval used to show the tool's raw name and a block of JSON. The
  card now leads with one sentence ("Agnes wants to **share** *Q3 board deck*
  with dana@example.com as Editor."), lists each setting the call changes as a
  labelled line, warns before an irreversible or public-making change, and
  keeps the raw arguments behind "Technical details". The artifact's title and
  link are resolved on the server for the session's own access, never taken
  from the model's arguments. Comment, reply and new-version cards are
  unchanged.
- **A link password no longer appears in clear text on its approval card**,
  in the card replayed after a reconnect, or in the Slack approval nudge. It is
  shown as "(hidden)".
