### Changed
- App files (uploads, the Files section and the cover image on an app's page) are switched off by default behind a new `features.data_app_files_enabled` switch, editable in Server config. While it is off, every file route answers `503 data_app_files_unavailable` with `reason: coming_soon`, `agnes app files` and the MCP file tools say "App files are not available yet.", and the Apps page shows Files and the cover pencil as "Coming soon".

### Added
- App files can now be stored on any of three backends, chosen by `data_apps.object_store.backend` in Server config (default `s3`, so existing configs keep working): `s3` for an S3-compatible bucket with the key pair in the vault, `gcs` for a Google Cloud Storage bucket reached with the instance's service account (no key), and `local` for a folder on the data disk (default `${DATA_DIR}/data-apps-files`, always inside the data directory). A store that cannot be reached answers `503 data_app_files_unavailable` with `reason: gcs_unavailable` or `reason: local_root_invalid`.

### Fixed
- Listing an app's files now answers `503 data_app_files_unavailable` when no file store is configured, as the other file routes already did, and the Files section and cover dialog show "File storage is not set up on this instance" instead of an upload form that fails.
