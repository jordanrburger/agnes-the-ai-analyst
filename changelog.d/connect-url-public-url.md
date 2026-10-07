### Fixed
- A BigQuery `credential_missing` / `credential_expired` refusal now builds its
  `connect_url` from the instance's public URL (`PUBLIC_URL`, then
  `server.public_url`), the same value the Google callback uses, instead of
  `AGNES_BASE_URL` / `SERVER_URL` with a `http://localhost:8000` fallback that
  sent people to a localhost link. An instance with no public URL sends a
  root-relative link, which `agnes query` prefixes with the server it is
  talking to and no longer splits across lines in the hint; the catalog page's
  table preview keeps linking only an absolute `connect_url`, because without
  a public URL the connect flow itself answers `public_url_unset`.
