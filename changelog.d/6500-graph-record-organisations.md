### Added
- **The Record Route can add Organisations from an Entity List an admin names, with no LLM call (`graph.record_organisations`, `graph_record_organisations`, off by default).**
  Name a registered table in `graph.organisation_list_table`, with its id and name columns. Each row becomes one Organisation keyed by
  its id, so two organisations with the same name stay apart, and a skill or organisational memory item that names exactly one row is
  linked to it. A name that matches two or more rows links to neither. Only the id and name enter the graph. A caller sees these
  Organisations only if they may read the list table. The table can't be internal or carry an access policy; attaching one later hides
  them at once, and the next sweep removes them. To fix a link, correct the row: the next sweep re-derives it.
- **`agnes admin graph organisations review` (`GET /api/admin/graph/organisations/review`) shows what the Entity List could not settle.**
  It lists names that match several rows, Organisations from other evidence whose name is not on the list, and those that match exactly
  one row as proposed merges; `--plan-out` writes them as a plan for `agnes admin graph merge --plan`, each marked disjoint
  with `allow_disjoint` off for the admin to turn on after review. It writes nothing in the graph.
- **`scripts/leak_matrix.py` takes `organisation` as a `fact_subjects[].source`,** reading the list table as the persona and counting a
  policied answer as unreadable.
