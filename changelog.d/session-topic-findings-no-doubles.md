### Fixed
- **Topic Findings no longer count the same evidence twice.** A Category whose failures or signals
  all sit in one of its Topics was flagged alongside that Topic with the same numbers. Now only the
  Topic is flagged. A live double closes on the next daily check, unless it is dismissed or a
  proposal references it. The Category is flagged again once another Topic adds to the count.
