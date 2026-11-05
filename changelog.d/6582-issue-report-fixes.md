### Fixed
- **A reply or a resolve from the team answering a report inside Agnes now notifies the reporter and
  its participants** ("New reply", "Resolved"), never the person who acted. Reports the support tracker
  holds keep their tracker notifications.
- **"Waiting for your reply" is now under Needs you in the Inbox**, and is marked handled once the
  reporter or a participant replies, the report stops waiting, or it is resolved.
- **A report filed from a page that needs a right goes to the coordinators**, instead of a team whose
  members cannot see it, and cannot be reassigned to such a team (`409 responder_cannot_see`).
- **A reply from a responder team shows the team's name** to the reporter instead of "Admin".
- **A ticket the support tracker closes no longer says "Replies closed" when a reply still opens a
  follow-up ticket**; the notification says "Ticket closed. A reply opens a follow-up ticket".
- **`agnes admin issue rubric show --json` output can be passed to `agnes admin issue rubric set`**:
  the read-only fields it prints are ignored, and unknown fields are still refused.
- The empty My reports page now says Report a problem is in the Help menu.
