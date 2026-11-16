### Added
- **Agents and people can see what a page looks like before calling it done.** A render opens an artifact
  version or a web address in a headless browser on the Agnes server and returns screenshots at up to three
  screen sizes plus the console errors, uncaught exceptions and failed requests it hit, bound to the exact
  version. MCP tool `artifact_render` (the agent sees the images), CLI `agnes render`, REST
  `POST /api/render-jobs`. Artifact versions open with the caller's own read access through a single-use
  grant; web addresses open with no Agnes credentials and only where the instance's sandbox egress rules
  allow, with internal addresses and cloud metadata always refused. Results are visible only to the caller
  and are deleted after `render.retention_minutes`. Needs Postgres and the apps-runner sidecar; behind the
  rollout switch `artifact_content_and_design_separation` (off by default). See
  [Seeing a page in a browser](/documentation/artifact-render).
