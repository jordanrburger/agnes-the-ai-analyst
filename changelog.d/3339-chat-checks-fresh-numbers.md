### Changed
- **Ask Agnes checks a number you pick on a report that opens its numbers in
  one request against a fresh computation for you,** in a conversation only you
  can read. It no longer reads an older kept result: the answer says when the
  numbers were computed, a *mismatch* means the current data differs from the
  page, a number that cannot be placed by its key or a single row (or that
  readers can filter, or that sits on a page of an older version) stays
  unverified, and a failed computation is reported instead of falling back to
  older numbers. Asking never requests a security review. A saved link to
  *Check numbers* on such a report now explains that the report computes your
  numbers when you open it.
