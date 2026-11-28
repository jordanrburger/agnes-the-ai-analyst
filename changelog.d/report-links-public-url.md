### Fixed
- **Issue report links point at the instance's public address behind a proxy.** The "Open in Agnes"
  link in a new-issue notification and the report `url` in the issue connector API now take the
  public URL from `PUBLIC_URL`, then `server.public_url`, then `AGNES_BASE_URL` or `SERVER_URL`, and
  use the request's host only when none of them is an absolute `http(s)` URL. Notifications for
  system-filed reports leave the links out instead of sending relative ones when no public URL is set.
