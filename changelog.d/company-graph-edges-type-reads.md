### Added
- **A switch for reading one relationship type from its own edges in SharePoint document mode**
  (`graph.type_first_edges`, off by default, under Knowledge → Knowledge Graph). On, a Knowledge Map or `graph_edges`
  read of one relationship type that names no node starts from that type's own edges and checks endpoints only
  on edges the reader can see. Such a read no longer runs past the time limit when a reader can see only a few
  edges of a large type, and is a few seconds slower when they can see most of one. What each reader sees is
  unchanged. Collection mode is unaffected.

### Changed
- **The Node graph settings group in Server configuration is now called Knowledge Graph**, the product's name
  for it. The settings in it are unchanged.
