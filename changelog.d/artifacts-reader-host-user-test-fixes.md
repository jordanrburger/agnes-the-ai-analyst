### Fixed
- **Artifacts: the reader host follows an admin's "view as" correctly.** A
  reader session opened before an admin started (or switched, or left) view-as
  kept answering as the earlier person, so the viewed-as person could appear
  to read an artifact they have no access to. Starting or ending view-as now
  makes that admin's reader sessions stale, and the next link signs in again
  as whoever the main site currently shows, read-only during view-as.
- **Artifacts: a password-protected link unlocks in a browser.** Submitting
  the password form was refused by the reader host's own origin check and
  showed an unstyled error page; the form now works and a wrong password
  shows the form again.
- **Artifacts: a link that does not open shows a page, not JSON.** A browser
  opening a reader link it cannot read (or any unknown address on the reader
  host) gets the reader host's own "Nothing to read here" page.
- **Artifacts: readers who may not comment are not offered a comment box.**
  The review page says "Comments are closed for you on this artifact" where
  the composer would be, and selecting text no longer opens it.

### Added
- **Artifacts: "Sign out of the reader host"** in the reader menu, for a
  signed-in reader. It ends only the reader-host session, so a public link can
  be read as an anonymous visitor again.
