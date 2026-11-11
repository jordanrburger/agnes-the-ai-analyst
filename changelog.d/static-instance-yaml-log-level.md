### Fixed
- **An instance configured only through the server-config overlay no longer logs an ERROR on every start.**
  A missing static `instance.yaml` next to a writable overlay that supplies settings is now logged at INFO;
  an unreadable or empty static file, or a missing one with no, an empty or a corrupt overlay, still logs
  the ERROR.
