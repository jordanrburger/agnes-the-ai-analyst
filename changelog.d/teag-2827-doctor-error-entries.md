### Fixed
- **`agnes doctor` shows earlier CLI errors as whole, dated entries.** The bundle's error section used to be the last 80
  lines of `last-error.log`, which for a long network traceback started mid-entry with no time and no request, and read
  as doctor itself failing. It is now headed "Errors from earlier commands" and holds the last 5 entries, each with its
  time and request line and the end of its traceback (the start of a long traceback is cut and marked). After writing
  the bundle, doctor names the newest error when it is less than a day old.
- **BREAKING** for scripts reading `agnes doctor --json`: `client.recent_errors` is now an object with `entries_total`
  and `entries` (`time`, `context`, `lines`, `lines_dropped`) instead of a list of lines.
- **`agnes issue report --attach-doctor` removes tokens and passwords from what it attaches**, as `agnes doctor` does.
  It used to send the doctor's client section, error log included, unredacted. It attaches the newest error entries
  that fit the report's size limit.
