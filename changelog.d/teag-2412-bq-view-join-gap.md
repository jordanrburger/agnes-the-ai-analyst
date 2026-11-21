### Fixed
- **A BigQuery statement over a view that BigQuery reports no tables for is refused however it is written.** While
  some BigQuery tables read as each person, Agnes now checks each object a statement names that BigQuery's table
  list does not hold, so a view whose source tables BigQuery does not report (for example a view over a view in a
  linked dataset) is refused inside a join as it already was on its own. The refusal names the view when it is
  registered and the caller can see it.
