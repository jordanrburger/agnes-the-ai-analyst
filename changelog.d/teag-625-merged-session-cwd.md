### Fixed

- **Projects on the home page counts sessions that also stream live telemetry.** When an uploaded
  transcript is merged into a telemetry session, the session store now keeps each transcript line's
  working directory and the projection writes it to the usage events, so these sessions count toward
  Projects and carry their `cwd` in the admin usage export and `agnes admin ask`. Sessions merged
  before this release get it back on the next `agnes admin telemetry reprocess` while their uploaded
  file is still on the server. A session marked private keeps no working directory, in its stored
  events or its usage events. Sessions known only from telemetry still have no working directory,
  because Claude Code's telemetry does not send one.
