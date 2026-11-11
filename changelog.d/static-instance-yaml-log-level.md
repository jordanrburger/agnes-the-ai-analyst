### Fixed
- **An instance configured only through the server-config overlay no longer logs an ERROR on every start.**
  A missing static `instance.yaml` next to a writable overlay is now logged at INFO; an unreadable or
  empty file, or a missing one with no overlay, still logs the ERROR.
