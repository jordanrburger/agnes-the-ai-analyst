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
