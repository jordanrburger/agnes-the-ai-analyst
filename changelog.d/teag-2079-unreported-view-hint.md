### Fixed
- **A BigQuery query refused because BigQuery reported no tables for it now says so.** While some BigQuery tables
  read as each person, Agnes refuses such a statement; the message used to blame a script or too many tables. It
  now names the case of a view over a view in a linked dataset, where this can happen, and what an admin can
  change: make the view read its source tables directly, or have the share expose the table rather than a view.
  What is refused is unchanged.
