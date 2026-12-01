### Fixed
- A reader's filtered run (a report filter or a chosen value on a shared-data artifact) no longer waits up to a minute behind long background jobs: it now has its own worker slots and comes back in a few seconds.
