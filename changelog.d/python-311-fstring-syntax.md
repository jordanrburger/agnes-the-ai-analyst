### Fixed
- **The server imports again on Python 3.11, the oldest version Agnes
  supports.** One f-string in the web router used syntax that only Python 3.12+
  accepts, so on 3.11 every import of the app failed with a `SyntaxError` while
  the 3.13 image and CI stayed green. A test now checks the whole tree parses
  on the minimum Python `requires-python` declares.
