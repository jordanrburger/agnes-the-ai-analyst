### Fixed
- **A rejected corporate-memory lesson no longer comes back as a new proposal
  when it is taught again in other words.** The improvement agent compares each
  lesson with recently rejected proposals (semantically when embeddings are
  installed, by word overlap otherwise). A lesson that matches is recorded as
  evidence on the rejected proposal instead of being proposed again, and the
  run counts it. It is proposed again only once two people who did not support
  it before teach it in conversations held after the rejection, or when someone
  suggests it on purpose with **Suggest for everyone**; that proposal names the
  proposal it reopens and repeats the rejection note.
