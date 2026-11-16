### Fixed
- **Sheets with whole-column or whole-row references (`A:A`, `$F:$I`, `1:1`)
  import and recalculate quickly.** The spreadsheet engine in the server and
  the editor moves to a patched IronCalc build (`0.9.1-agnes.1`) that no
  longer scans all 1,048,576 rows of a full-column reference, so a workbook
  that used to time out on import now opens. An approximate `MATCH` or
  `VLOOKUP` over a whole column with blank cells below the data now returns
  the answer Excel gives. An existing Sheet draft is recomputed by the new
  engine the next time it is opened, downloaded or written, and restoring a
  version published before the upgrade recomputes it too; a published version
  keeps the values it was published with until the next publish. An editor tab
  left open during the upgrade asks to reload and loses its last unsaved edit.
  If the server is rolled back to the older engine, Sheets saved by the new one
  stay readable but editing them is unavailable until the patched engine
  returns. Sheets need a linux x86_64 or macOS arm64 server; on other platforms
  (for example a linux/arm64 local Docker lab) Sheets report the engine as
  unavailable. Behind `features.artifact_sheets`.
