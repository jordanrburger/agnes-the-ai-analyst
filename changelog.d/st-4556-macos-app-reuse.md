### Internal
- A push to `main` no longer packages the macOS app again when nothing it is
  built from changed: `macos-app.yml` keys the app by the trees and files it
  is built from and reuses the newest unexpired app `main` packaged under the
  same key, after checking its files against its metadata. The image then
  carries that earlier build, so its build id and source commit are the ones
  of the run that packaged it. A changed input, a failed check or an expired
  artifact packages the app on macOS as before.
