### Fixed
- **A BigQuery query with a backtick-quoted column or alias is no longer
  refused for naming a warehouse path.** While some BigQuery tables read as
  each person, a non-admin's query used to be refused
  (`passthrough_path_unsupported`) as soon as it held a backtick anywhere, so
  `` SELECT SUM(r.`orders`) FROM ... `` or `` AS `group` `` failed even though
  it names no table path. A backtick-quoted plain identifier (letters, digits and
  underscores, not starting with a digit) that is not followed by a `.` now
  passes this check. A quoted path (`project.dataset.table` or `dataset.table`
  inside the backticks), a quoted name followed by a dot (`` `dataset`.table ``,
  `` `alias`.column ``), and a quoted name holding a dash, space, backslash or
  nothing are still refused, as are multi-part table names, with or without
  backticks.
