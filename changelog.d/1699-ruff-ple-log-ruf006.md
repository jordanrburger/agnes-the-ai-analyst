### Fixed
- **A chat message that is not delivered after the reply wait runs out no
  longer logs a meaningless `NoneType: None` traceback.** The server log keeps
  the traceback only when there is an exception to show.

### Internal
- The required ruff gate now also checks the PLE, LOG and RUF006 rule
  families. Invisible Unicode characters in three control-character patterns
  and in two tests are now written as escapes (the patterns match exactly the
  same characters), exception logging outside an `except` block passes the
  exception explicitly, and a test server keeps references to the tasks it
  starts.
