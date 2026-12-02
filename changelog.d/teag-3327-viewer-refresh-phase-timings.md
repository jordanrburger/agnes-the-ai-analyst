### Added
- **A slow per-reader report open can now be explained without shell access.**
  Every per-reader live-data refresh, progressive or inline, writes one
  `artifact.data.viewer_refresh_timed` audit row when it ends, with the
  milliseconds spent admitting the request, waiting for the reader's refresh
  lease, preparing, waiting for query slots and Postgres connections, running
  the queries, publishing entries and finishing, under the refresh request's
  correlation id. The same phases reach Prometheus and Datadog as `refresh_*`
  labels of `agnes_artifact_live_phase_seconds`. Report content does not
  change; an inline refresh answers after one extra audit write (TEAG-3327).
