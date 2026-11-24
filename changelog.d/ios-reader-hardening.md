### Fixed
- **In the iPhone app, an artifact can no longer open links by itself.** A link in the artifact reader opens another
  Page, artifact, site, mail or phone call only after a real touch, one per touch, and leaves the app without asking
  only when the touched link itself leads there. Otherwise, and with VoiceOver, Switch Control, a hardware keyboard or a
  long press, the app asks first and names the destination. A link to an artifact or Page the app cannot open asks too. Plain `http` links no longer open.
- **Signing out of the iPhone app keeps trying until its token is revoked.** The retry no longer stops once
  notifications stop, and now also covers sign-ins without notifications and a sign-in replaced by a new one.
