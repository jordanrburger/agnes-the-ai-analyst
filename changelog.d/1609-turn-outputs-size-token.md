### Fixed
- **A chat on an instance without an object store no longer re-reads every
  large output file at the end of each turn.** When the engine lists a file
  without a modification time (the kai-agent engine), a file over 256 KB is
  compared by its size instead of being downloaded and hashed again.
