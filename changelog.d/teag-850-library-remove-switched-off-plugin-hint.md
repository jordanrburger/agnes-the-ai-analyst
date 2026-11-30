### Changed
- **`agnes library remove plugin <id>` now says where to go when it answers `not_found`.**
  A built-in plugin whose feature is switched off is hidden from the Library by design, so
  the command cannot see it; it now adds a line pointing to
  `agnes marketplace remove agnes-builtin/<plugin>`, which takes such a plugin out of your
  stack (`hint` in the `--json` body). The server's answers are unchanged.
