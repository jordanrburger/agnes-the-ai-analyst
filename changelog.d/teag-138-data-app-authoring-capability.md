### Changed
- **BREAKING** Creating a hosted data app, pushing code to its repository, deploying it and
  changing its `data_identity` now require the new `data_app_authoring` capability, instead
  of being available to every signed-in account. Admins are unaffected (they short-circuit
  every access check); for anyone else an admin grants it on `/admin/access` under
  Capabilities. Reading, listing, stopping and deleting an app are unchanged, as is editing
  a description and cataloguing an app that runs elsewhere (`repo_mode='linked'`), and
  per-app `data_app` grants keep meaning exactly what they meant. See
  [`docs/RBAC.md`](docs/RBAC.md) → *Authoring an app is its own capability*, which also
  records what the capability does not reach.

### Fixed
- Withdrawing someone's ability to author data apps now takes effect on their next
  request. The gate is re-read per request on deploy, on minting a git credential and on
  the git push itself, so it no longer waits out an authoring credential already issued.
- Minting a git credential for an app whose owner may not author now fails with
  `409 owner_cannot_author` instead of returning a credential the git surface refuses —
  the credential carries the owner's identity, not the caller's. Cloning and fetching an
  app's source are unaffected, through the chat sandbox as well as directly: reading is
  not authoring.
