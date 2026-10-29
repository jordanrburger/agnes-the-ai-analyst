### Fixed
- **Duplicating an agent keeps its tables.** The copy now keeps every table in the
  agent's scope that you can read, and a table you cannot read is reported as left
  out (`dropped` kind `table`) instead of being dropped silently. Applies to the
  **Duplicate** action on the Agents page and `agnes agent duplicate`.
