### Added

- Artifacts: `artifacts.download_mode` (`redirect` default, or `stream`) controls whether `/raw?download=1` redirects to a presigned object-store URL or is served through Agnes as an attachment, for stores readers cannot reach. Editable live in `/admin/server-config`; saving any other Artifacts field there keeps the stored mode instead of resetting it to `redirect`.
