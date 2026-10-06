### Fixed

- **`agnes self-upgrade` on Windows no longer rolls back every build made in
  January–September.** The build stamp wrote the month zero-padded
  (`1.3.0+2026.09.N`), the wheel filename — which `/cli/latest` advertises —
  spells it `2026.9.N`, and the Windows deferred installer compared the two as
  strings, so the freshly installed CLI always "failed" its check and was
  rolled back (`smoke failed for <version>`). The stamp is now written in its
  canonical form, so the advertised and installed versions are the same
  string, and the Windows check compares versions rather than spellings.
  Older Windows CLIs pick up the next build on their own.
