### Fixed
- A refused Library upload now shows the server's hint on whom to ask for the Editor level instead of "Upload failed: HTTP 403".
- The Share dialog tells you to sign in again when your session has expired instead of "Try again".
- The data app page no longer shows the owner twice for a viewer.
- `data_app_set_data_identity` now waits as long as a rollback does, so a redeploy no longer comes back as an empty error while it is still running.
