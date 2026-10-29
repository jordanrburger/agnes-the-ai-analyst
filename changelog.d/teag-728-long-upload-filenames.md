### Fixed
- **An upload with a file name longer than the filesystem allows no longer
  fails with a server error.** `POST /api/upload/artifacts` and the docs of
  `POST /api/store/entities` now shorten a name over 255 bytes (UTF-8) and
  keep an extension of up to 63 bytes; a longer extension is not kept, and the
  name is cut to 255 bytes. The response returns the stored name. A file added
  to a collection whose extension is over 63 bytes is stored without it
  instead of failing.
