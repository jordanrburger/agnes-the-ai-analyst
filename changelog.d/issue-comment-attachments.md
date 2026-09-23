### Added
- **A file that comes with a support reply now reaches the reporter.** A
  support agent who answers with a screenshot used to arrive in the issue
  thread as the literal word `[image]`, with nothing on the page saying an
  attachment had existed — while the reporter's own screenshot travelled the
  other way intact, which is what made the gap easy to miss. The inbound
  push now names each file, this instance fetches the bytes once through the
  outbound credentials it already has, stores them beside the report, and
  serves them from `GET /api/issues/{issue_id}/attachments/{attachment_id}`
  under the same ownership check as the screenshot route.

### Changed
- **The issue-thread renderer draws an image only when this instance minted
  its URL.** A same-origin `/api/issues/…/attachments/…` path renders as a
  picture; every other image URL keeps rendering as its own source text, as
  before. A comment body is written by whoever can reach the customer's
  support tracker, and an image loads with no click — so an arbitrary remote
  one is a tracking pixel that reports the reporter's IP address and the
  moment they opened the thread. A file that is not an image is offered as a
  download and never typed inline.
