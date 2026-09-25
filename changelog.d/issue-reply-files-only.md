### Changed
- **The reply box on an issue shows attached files as they will be sent.**
  An attached image now previews as the picture, and any other file as a chip
  naming it, directly under the text, which is where the sent comment and the
  support ticket put them. Before, they showed only as a list of names under
  the box, and it was easy to miss that an image was attached.

### Added
- **A comment can be only a file.** Attaching a PDF or a screenshot and
  posting with no text now works. `POST /api/issues/{id}/comments` accepts an
  empty `body` when `attachment_count` announces at least one file. If none of
  the files reaches the support tracker, the comment is not sent and is marked
  so, rather than going out empty. Blank text with no file is still refused.
  Needs the support intake to accept a comment with no text, which it does
  from its 2026-09-25 build.
