### Fixed
- **A hosted data app's script can no longer use its author's preview link to
  run as you on the main Agnes origin.** The app proxy now accepts an in-chat
  preview cookie only when your own session belongs to the person the preview
  was opened for. Before, an app served on its own subdomain could write its
  author's preview cookie into your browser and send you to the app's main-origin
  address, where its code ran with your Agnes session. Your own in-chat preview
  works as before. The remaining risk of app script writing a second session
  cookie on app subdomains is accepted and documented under Hosted Data Apps in
  `docs/architecture.md`.
