### Changed
- **BREAKING: a new artifact version keeps its base version's design system.**
  Publishing a version without `design_system` used to remove the
  artifact's design system, so every caller had to send it again. It is now
  inherited from the version the edit was based on. To remove it, send
  `"design_system": null` (REST), `clear_design_system=true` (MCP
  `artifact_update`) or `--no-design-system` (`agnes artifact update`).
- **Design-system references are stored by id.** A reference given as
  `<slug>@<n>` is saved as `ds_<id>@<n>`.

### Fixed
- **A design-system reference could bind to another owner's system.** After
  a design system was deleted and its slug reused, a later version of an
  older artifact silently picked up the new system. References are now
  stored by id. Existing slug references were rewritten only where the
  system holding the slug is provably the original. The rest are marked
  unresolved, and inheriting one is refused with
  `409 design_system_unavailable` instead of guessing.
- **The artifact's design system could describe a version readers were not
  served.** This happened after an older upload finished late, or after a
  publish while the head was pinned. The artifact's reference now always
  follows the head version.
- **The approval card now says whether a version keeps, replaces or removes
  its design system,** and it refuses in advance a publish whose inherited
  design system is gone.
