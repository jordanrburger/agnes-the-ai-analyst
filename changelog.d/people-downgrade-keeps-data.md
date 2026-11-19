### Fixed
- **Rolling the database back below the People section no longer loses what people and admins wrote.** The downgrade
  of the People revisions keeps job descriptions, help records, directory corrections, Capabilities, Capability
  evidence, agent units and agent placement in `directory_downgrade_stash`, and the upgrade puts them back with the
  same ids, so an admin edit made from a correction keeps its `report_id`.
- **Search ranks a person whose name or email is exactly what you typed first.** A name that starts with the query
  comes next, then the existing order.
