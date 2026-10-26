### Fixed
- **A hosted data app's script can no longer plant its author's in-chat preview
  cookie to run as you on the main Agnes origin.** Over HTTPS the preview cookie
  is now `__Host-adp_preview_<slug>`, which only the main host itself can set,
  and the app proxy reads only that name. Before, an app served on its own
  subdomain could write the bare cookie for the parent domain and send you to
  the app's main-origin address, where its code ran with your Agnes session.
  Previews open during the upgrade need reopening. The remaining risk of app
  script writing a second session cookie on app subdomains is accepted and
  documented under Hosted Data Apps in `docs/architecture.md`.
