### Fixed
- `agnes stack add` / `agnes stack remove` (and `POST /api/stack/subscribe`) now accept a package or domain slug as well as its id, and an unknown reference answers `404 no_such_resource` with a hint instead of reporting success while nothing entered the stack.
