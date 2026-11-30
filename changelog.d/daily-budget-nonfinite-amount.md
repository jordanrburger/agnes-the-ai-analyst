### Fixed
- `agnes admin user daily-budget set` now reports an invalid amount instead of
  an internal error when given `nan`, `inf`, or a number too large to represent.
