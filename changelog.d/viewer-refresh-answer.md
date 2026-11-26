### Fixed
- **A per-reader report with many queries reports a finished refresh sooner.**
  Once a viewer-mode refresh has committed, its answer re-checks every entry
  against one read of the table registry instead of reading it again for each
  entry. The live-data status the artifact viewer polls checks each entry once
  instead of three times, under one registry read.
