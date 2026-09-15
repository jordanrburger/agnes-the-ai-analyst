### Added
- **A "Privacy" link now appears in the app footer and on the pre-auth login
  pages.** It opens the existing `/privacy` content as a dismissible in-app
  popup instead of navigating away from the app shell; if the operator has
  set their own `instance.privacy_policy_url`, the link opens that external
  document in a new tab instead. Previously `/privacy` existed but nothing
  in the UI linked to it.
