### Fixed
- **A render of a clean artifact page no longer reports an uncaught exception.** Every artifact render ended
  `errors_found` with "Failed to read the 'serviceWorker' property from 'Navigator'", raised by the browser's
  own service-worker block in the sandboxed artifact frame, not by the page. Service workers stay blocked; the
  block no longer throws there. Behind the rollout switch `artifact_content_and_design_separation`, not yet on
  by default.
- **A publish refused because the artifact's look is locked no longer uses up a version number.** A refused
  whole-page or Markdown update (CLI, MCP, REST or the web editor) used to make the next successful version
  skip a number; the lock is now checked before a number is taken. Behind the rollout switch
  `artifact_content_and_design_separation`, not yet on by default.
- **An imported artifact keeps its source version numbers.** Importing an archive used to renumber the
  versions `1..N`, so a source with a deleted version 5 came in shifted and `/v/<n>` links pointed at the wrong
  version; now version 7 stays version 7 and a deleted one stays a gap. Behind the rollout switch
  `artifact_knowledge_spaces`, not yet on by default. See [Artifacts](/documentation/artifacts).
