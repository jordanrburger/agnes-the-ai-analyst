### Fixed
- **Checking or publishing a large Library bundle no longer freezes the instance for everyone.**
  Unpacking, building and checking an uploaded skill, agent or plugin bundle now runs off the
  request loop on every Library route that handles one: the bundle check, the dry-run, create,
  edit, restore version, delete, plugins composed from components, and the bundle export and
  import. Before, one member checking a 2,000-file plugin stalled every other request, chat
  included, for 2 to 3 seconds.
