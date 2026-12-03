### Changed
- **Filters and parameters on a report that opens in one request answer without a stored run.** With the
  rollout switch `artifact_live_direct` on, changing a filter or a parameter on a per-reader live-data report
  sends the new values with the same one request the report opens with, checked by the same rules as before,
  and shows each number as soon as it finishes. A selection the reader already saw in the visit shows again at
  once, without asking the server, and nothing is kept on the server. A refused filter fails only its own
  number. These runs count against the reader's own daily limit of filtered numbers and the account's hourly
  filtered-run limit, not the report's hourly filtered-run budget or its daily refresh count, and never stop
  the reader from opening the report. Such a filtered number shows no verification chip.
