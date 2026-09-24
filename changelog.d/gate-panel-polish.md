### Fixed

- The artifact detail page's per-reader data security-check panel now
  reflects the combined gate: a version whose code review passed but whose
  author is not an approved live-data author now shows "Held", never
  "Approved — readers see their own data.".
- The panel's "this instance has no automatic check" sentence no longer
  appears next to a version the deterministic scan itself flagged; it now
  shows only when the hold is `needs_admin` for lack of an automatic check
  (no server-side model, or the check switched off).
- The panel shows the approver's name or email instead of an internal id
  (`admin:<uuid>`); the model reviewer id is unchanged.
