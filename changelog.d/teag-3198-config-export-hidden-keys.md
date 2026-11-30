### Fixed
- `agnes admin config export` lists invalid and unknown setting paths separately
  on stderr and in YAML comments, including YAML saved with `--out`. JSON still
  contains only the exported settings.
