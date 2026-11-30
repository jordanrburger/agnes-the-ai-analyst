### Added
- **Artifact links tapped in other apps open in the iPhone app.** A link to an artifact on the artifacts host opens its
  Page, version or comment in the app, in the account of its server. Links you cannot open there, and links with
  campaign tags, stay in the browser. The host tells Apple about the app through `/.well-known/apple-app-site-association`
  while `push.apns.team_id` and `push.apns.topic` are set; the app has to be built for that host.
