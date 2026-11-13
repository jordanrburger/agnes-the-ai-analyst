### Fixed
- **Pages opened in the artifact viewer count as reads, and links and passage comments work in them.** Reading a Page in the viewer records the read and the visit the reader's own Page did, and its links and text selection behave as on the main document. Comparing versions still records nothing.
- **The artifact viewer measures reading time and scroll depth again.** A reader's own open in the viewer is measured under their name, with the "Reads, time and scroll depth are recorded" notice; an admin viewing as someone else is never measured.
- **Older approved versions show their live data in the viewer.** A reader who opens an earlier, approved version of a per-reader dashboard gets their numbers; a version whose security check has not passed still gets none, whichever version is shown.
- **Play works for embedded videos and designs on the guest reader page.** People reading a public link without an account can play YouTube, Vimeo, Loom and Figma embeds after confirming, as on the review page.
- **"Open in the reader" keeps you in the reader for the whole browser session, for that artifact only.** Before, the choice lapsed after 30 seconds and the next link sent you back to the viewer.
- **Readers of a public link never see an author's or owner's email.** Without a display name, people appear under a neutral label in the version list, comments and status bar; signed-in readers see the email as before.
- **A password-protected artifact in the viewer asks for the password, not a sign-in.**
- **Viewer reads are counted per reader in usage analytics**, instead of being merged into one anonymous open per artifact.
- **Embedded previews never open a live-cursor connection.** With live cursors on, a comparison preview stays fully offline and a reading frame reaches only its own reader host.
