### Changed
- **Shared artifact links open the in-app viewer for members (with the `artifact_viewer` switch on).** A
  person who opens a `/p/<share>` link in a browser tab and has access is forwarded to `/artifacts/<id>`,
  keeping where the link pointed: `/v/<n>` → `?version=`, `/pages/<page>[/v/<n>]` → that Page, `/review` →
  Comments open, `#rv-thread-<id>` → that thread (also across the first sign-in), `#present` → Present,
  Version history → the Versions section, the Pages list → the viewer. The viewer now keeps `?version=` in
  the address while an older version is open, so reload and Back return to it. A browser that has signed
  in to the reader host before but has no session right now is checked once on the main origin
  (`GET /artifacts/open`) when it opens a public link; strangers on public links never touch the main
  origin. Frames, link previews, agents, scripts, raw and Markdown requests, active password links, admin
  view-as, people reading a public link without their own access, and navigation inside the reader keep
  the reader host. The viewer's own Open links stay on the reader (`?reader=1`, removed from the address
  after load). UTM tags survive the round trip. The shared link itself does not change, so Rotate link
  still revokes it.

### Fixed
- **A signed-in person without access gets the request-access page from more reader links.** An older
  version (`/v/<n>`), a Page's version, Version history, the Pages list and a diff now redirect to
  `/artifacts-access` like the document and review pages do, instead of "Nothing to read here".

### Added
- **Guest reader for outside readers of a public artifact link (with the `artifact_viewer` switch on).** A
  signed-out visitor who opens a public `/p/<share>` link in a browser tab gets a slim Agnes page: the
  viewer-style bar (title, version, status, owner and last update, Present, Comments with a sign-in prompt,
  Sign in, and ⋯ with Copy link, Download as Markdown and Copy for ChatGPT or Claude), the date the link
  stops working when it has an end date, the viewer's review-date notice when the viewer shows it,
  Contents for documents with Pages, and the author's document in a frame below the bar
  (`/p/<share>/guest/frame`, framed by the reader host only) instead of a floating menu button over it.
  The author's For readers choices still hide Present, Markdown and Copy for AI. Present
  goes full screen. Frames, agents, scripts and signed-in readers keep today's document.
- **The status mark in the artifact viewer is the Draft/Final control (with the `artifact_viewer` switch on).**
  For people who can manage the artifact, the Draft or Final mark in the bar opens a menu: Draft or Mark as
  final (Reopen as draft when Final), each saying what readers see, and Set a review date, which opens
  that setting. Readers still see a plain mark.
- **Open in new tab opens the viewer on its own.** In the viewer's ⋯ menu, Open in new tab opens
  `/artifacts/<id>?standalone=1`: the same viewer, with everything the person can do there, without the
  Agnes sidebar and footer. Back to Artifacts opens the full app.

### Changed
- **Present's controls match Agnes.** The presentation toolbar is a compact floating bar with arrow
  buttons, the slide count, Slides, Full screen and Exit, in Agnes colours for light and dark.
