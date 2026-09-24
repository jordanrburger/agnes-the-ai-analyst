### Fixed
- **A file uploaded via the "+" menu now shows a chip and appears in the
  Files drawer.** The Data and Image/Document dialogs posted the file and
  showed only a toast, never registering it with the composer — the upload
  succeeded but nothing in the conversation said so, and repeated attempts
  could upload the same file several times. Separately, the Files drawer
  excluded the whole `uploads/` directory the same way it excludes bundled
  skill/scaffold templates, so an uploaded file could not be found there
  either even when the agent could see it.
