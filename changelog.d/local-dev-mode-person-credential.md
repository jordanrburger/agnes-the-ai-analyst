### Fixed
- **`LOCAL_DEV_MODE=1` no longer locks the dev user out of every endpoint that
  requires a signed-in person.** The auto-authenticated `dev@localhost` user
  now carries a session credential, so the `/api/memory/*` review API and the
  `/admin/improvement` page work on a dev server instead of answering 403
  "This endpoint requires a signed-in person's session or their own personal
  access token". Production behaviour is unchanged: the dev path runs only
  when `LOCAL_DEV_MODE` is set.
