### Fixed
- **The Object store credentials card in `/admin/server-config` no longer describes a keyless store as an S3 one.** For the `gcs` and `local` backends it no longer shows an `S3 default` endpoint (and no bucket for `local`). Its help text now says that those backends need no access keys.
