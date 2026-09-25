### Fixed
- **A file uploaded via the "+" menu now shows a chip and attaches to the
  next message.** The Data and Image/Document dialogs posted the file and
  showed only a toast, never registering it with the composer — the upload
  succeeded but nothing in the conversation said so, and repeated attempts
  could upload the same file several times. A co-drive session now refuses
  the upload outright with the same reason the paste/drop path already
  gives, instead of sending a message that points the agent at a path its
  ephemeral sandbox cannot reach, and a strip already at the 8-attachment
  cap is refused before uploading rather than after.
