### Changed

- **The admin Adoption cards, trend chart, top users and usage report answer in well under a second on a large
  instance, with the same numbers as before.** They read per-day usage tables once those are filled and checked,
  and fall back to the previous reads while the tables are filling, behind by many changes, or found to differ. The
  usage report by day now builds only the days the requested page covers.
