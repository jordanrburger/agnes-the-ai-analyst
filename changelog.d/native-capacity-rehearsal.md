### Fixed

- Native runtime migration validates resident sandbox capacity against a fresh rehearsal of the exact release, including paused-container reclamation and preserved files, instead of requiring historical source-provider allocations to fit in host memory. Full-host memory limits and reserves remain mandatory.
- Native sandbox admission serializes network creation and the configured resident-container limit across simultaneous requests, including when the shared memory reserve is disabled.
- Native bundle verification accepts Docker versions that expose empty configuration defaults or use manifest IDs in the containerd image store, while checking the exact image configuration digest and filesystem layers.
