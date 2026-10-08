### Fixed
- **An instance on the `e2b` sandbox backend no longer answers its first
  sandbox turn after an engine upgrade with "404: template 'kai-agent' not
  found".** The `customer-instance` startup script now builds the engine's
  E2B sandbox template in the team of the instance's E2B key on every boot,
  with the engine image's own `npm run e2b:build:prod`, between pulling the
  engine image and starting it; an existing tag is skipped and a failure only
  warns. See
  `docs/cloud-chat.md` → *Sandbox backend: E2B or local Docker*.
