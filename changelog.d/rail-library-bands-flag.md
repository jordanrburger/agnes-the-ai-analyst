### Changed
- **The Marketplace, Data Packages and Memory rail rows are opt-in.** They
  were rendering unconditionally for every signed-in caller on every
  instance. They now show only when the new `rail_library_bands` switch is
  on (`AGNES_RAIL_LIBRARY_BANDS` / `library.rail_bands` in `instance.yaml`,
  default off). The three sections stay reachable at their existing URLs
  (`/library?scope=available`, `?section=data_package`,
  `?section=memory_domain`) and are listed inside the Library page itself;
  with the rows hidden, the rail's Library entry highlights for all three
  instead of lighting nothing.
