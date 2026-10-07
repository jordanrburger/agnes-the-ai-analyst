### Fixed

- Many analysts running `agnes update` at once no longer slow the whole server down: building the initial-workspace zip and listing its files now run off the request loop.
