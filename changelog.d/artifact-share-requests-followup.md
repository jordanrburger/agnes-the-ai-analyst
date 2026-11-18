### Added
- **Access requests inside Share (artifact viewer).** Pending requests sit at the top of Share under
  "Waiting for access · Share and Decline apply right away". Share and Decline take effect when the Undo
  toast closes; the row stays as "Sharing…" or "Declining…" until then, and Save waits for it. A role
  choice appears only when `artifact_quick_share` allows roles other than Reader. People granted while
  the dialog is open show up in People with access without counting as an unsaved change.
- **Offer ownership in the viewer.** Settings › Ownership shows the owner and "Offer ownership…"; while an
  offer waits it shows one "Waiting for <name> to accept" row with Cancel offer. The title menu offers the
  same dialog, or opens Settings while an offer waits. The person offered it sees Accept and Decline as a
  page note and in Settings. Owners no longer see the admin Transfer section; other admins see it disabled
  while an offer waits.
- **Recently opened: Find in history, × on every row and a History settings dialog.** The search is kept
  in the address (`?q=`). Rows you lost access to stay as locked placeholders. Retention is 7, 30 or 90
  days, capped by the admin limit, and Clear history lives in the same dialog. Opens in the artifact
  viewer now count.

### Changed
- **Artifact Share is one field and one list.** "Add people or groups" finds groups and people in one
  place (people from two typed characters, with Groups and People sections). "Who has access" lists the
  owner first, then groups and people, each with a quiet "Add end date" button, a role and a remove × that shows on hover.
  End dates show only once set or asked for, including for General access (a calendar button next to the
  select). The comment-rules line left Share; comment rules live in Settings › Access. A request row with
  one role reads "Share as Reader".
- **Access end dates in Share read as a chip.** A set end date is a neutral "Until <date>" chip that turns
  amber in the last 3 days; ended rows are dimmed with "Give access again". This also applies to the
  classic sharing panel.
- **Editor link dialog asks "Show it as: Card / Link"** with a small preview of each, and an EMBED tag
  marks the selected embed. Links that can't be cards say so.
- **Request access page in the viewer frame (with `artifact_access_request_context` on).** It says who
  gets the request and when the artifact was last updated; after sending it shows "Request sent …" with
  what happens next instead of a second form. It uses the instance name.
- **Guest reader notices.** A public link with an end date shows "This link stops working on <date>."
  The content's review date shows only where the viewer shows it, in the viewer's words.

### Fixed
- **`#access-requests` links from access-request emails open Share** in the artifact viewer.
