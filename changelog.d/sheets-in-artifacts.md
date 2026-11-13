### Added
- **Sheets: spreadsheets with formulas as artifacts.** Create a Sheet empty or from an uploaded `.xlsx`
  file and edit it in the browser with formulas and several sheet tabs. Everyone who can edit the
  artifact works on one shared draft and sees each other's changes within seconds; any of them can
  publish it. Readers get a read-only table with a "Download xlsx" item in the reader menu. Off by
  default behind the `features.artifact_sheets` switch; see the Sheets page in `/documentation`.
- **Sheets from the CLI and from assistants.** `agnes artifact sheet create | show | read | write |
  changes | import | export | publish | reset | rebase` works on a Sheet's draft, and assistants get
  four tools to create, read, fill and publish a Sheet. An assistant writes to a Sheet only when it
  created it or the owner granted it content editing.
- **Nine new `artifacts.limits` settings for Sheets** (cells, sheet tabs, import and unpacked size,
  workbook and change size, calculation time, memory and concurrency), editable in the server
  configuration like the other artifact limits.
- **Every artifact now records whether it is a document or a Sheet** (`content_kind` in the API);
  existing artifacts are documents, and the kind never changes after creation.
