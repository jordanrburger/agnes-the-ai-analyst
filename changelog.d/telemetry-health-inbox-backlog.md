### Fixed
- **Telemetry health now warns while the telemetry inbox fills up.** The
  verdict used to look only at batches that failed processing, so it read
  "Nothing refused" while stored batches piled up toward the 512 MiB cap,
  at which the receiver refuses most requests. It now reports **Close to the
  limit** once the inbox is half full or its oldest batch has waited two
  minutes, and says how many batches wait, how much of the cap they use and
  how far behind that puts the reports.
