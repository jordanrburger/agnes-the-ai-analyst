### Fixed

- Native runtime migration validates resident sandbox capacity against a fresh rehearsal of the exact release, including paused-container reclamation and preserved files, instead of requiring historical source-provider allocations to fit in host memory. Full-host memory limits and reserves remain mandatory.
