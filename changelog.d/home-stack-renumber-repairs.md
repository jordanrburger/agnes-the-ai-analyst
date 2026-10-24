### Fixed

- Postgres databases built from the new-look branches (stamped at an old `home_pins` / `home_layout` revision) now get `0382_usage_events_file_idx` and `0383_artifact_working_copies` applied when they move to main. Before, the startup repair skipped both, so the artifact editor failed on the missing `artifact_working_copies` table.
