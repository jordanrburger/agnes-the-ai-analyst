### Fixed
- **A malformed block in one session transcript no longer takes down the
  admin viewer or wedges the usage processor.** Session JSONL is parsed
  straight out of `json.loads` with no schema validation, so a block's
  `text` can be any JSON value — a transcript holding
  `{"type": "text", "text": 42}` made the admin transcript viewer return 500
  for that whole session, and made the usage processor raise on that file.
  The second was the worse of the two: the session-pipeline runner leaves a
  session that raised unmarked, so the same file failed again on every
  scheduler tick, forever, and no slash-command telemetry after it was ever
  recorded. Both readers now skip a non-string block and keep the real text
  around it, the same way the shared transcript reader does. The admin
  viewer additionally stops passing a non-string straight into the event
  `text` field it documents as a string.
