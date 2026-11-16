### Fixed
- **The artifact viewer reads a document the way its own link does.** Behind the
  `artifact_viewer` switch: an embedded video asks before it plays and then plays
  in the viewer and in Compare; downloads from inside the document work; a reader
  opens the version readers see, and an Editor sees which version that is in the
  version menu and the version list; a Page is read as a reading (counted as a
  read) instead of a plain preview; a newly published version no longer reloads
  the page under the reader, who gets a "vN has been published" notice with
  **Show it** instead; readers see the Draft mark again and the expiry warning
  ("Expires on …", "Expired on … the content may be out of date") on a Final
  artifact whether or not the new settings are on; a link to a section of the
  document (`#heading`) scrolls there; a password-protected public link asks the
  reader to open it once to unlock it instead of asking them to sign in; and
  **Open on the page** on a comment opens the review page instead of returning to
  the viewer.
