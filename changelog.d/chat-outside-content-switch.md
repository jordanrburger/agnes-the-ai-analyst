### Changed
- **The "This conversation read content from outside Agnes" banner is now off by default.** Recording what an admin's
  chat reads from untrusted sources, the banner with **I have checked the content**, and holding admin changes that
  would run at once (including the check for values first seen in outside content) now run only when an admin turns on
  **Check content from untrusted sources** in Instance settings, Chat section (`chat_admin_trust.enabled`). Almost every
  browser or web read set it off before. An instance that wants the extra safety net turns it on; the trusted-source
  lists apply only while it is on.
