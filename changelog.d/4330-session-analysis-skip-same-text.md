### Changed
- **Session analysis no longer pays again for a session whose text did not
  change.** A telemetry session that gets a new revision without new text, for
  example when its uploaded file merges with nothing the telemetry lacked, is
  recorded as analysed with no AI call. A new turn, an earlier turn that
  arrived late or a new tool error still changes what the model would read,
  and is analysed.
