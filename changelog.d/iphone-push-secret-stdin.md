### Fixed
- **`agnes admin push-secret set <env>` now takes the key file on stdin.**
  Its hidden prompt read one line, and an Apple push key (`.p8`) has several, so
  the server always refused the key. Without `--value-stdin` the command now
  exits before sending anything and names the working form:
  `agnes admin push-secret set production --value-stdin < /path/to/apns-key.p8`.
