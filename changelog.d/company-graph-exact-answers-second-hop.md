### Added
- **Exact answers can follow one more relationship.** With
  `graph.exact_answers` on, `POST /api/graph/aggregate`, `agnes graph aggregate
  --via` and the `graph_aggregate` tool take a `via`: one more relationship type
  from the first hop's source or destination, such as projects for a client and
  then that client's industry. Filters and group-by can read the far end
  (`on: "far"`) or the second relationship (`on: "via"`), `via.far_id` pins the
  far end, and `row_attributes` shows up to 5 attributes on each row without
  changing the number. A subject with no second hop the caller can read is
  counted as `no_via`, and grouping by the far end says the groups can overlap.
  The far end and the second relationship pass the same visibility rules as the
  first hop.
