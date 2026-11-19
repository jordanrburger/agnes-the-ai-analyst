### Changed
- **Vertex billing labels are sent on every instance.** Every Claude call to Google Vertex AI now carries
  the billing labels (`agnes_instance`, `agnes_workload`, `agnes_hostname`, `gcp_project_id`,
  `gcp_project_number` and the static labels in `ai.vertex.request_labels`), and Gemini generation calls through the
  Vertex SDK carry them in the request body, with no setting to turn them on or off. Calls through an
  Anthropic key, a gateway or an OpenAI-compatible endpoint carry no label, as before. A label that cannot
  be built is left out and the call goes out anyway. This replaces what this release's other entries say
  about the `vertex_request_labels` switch: nothing is off by default, and `POST /auth/llm/provision` sets
  no switch.

### Removed
- **The `vertex_request_labels` switch.** A `features.vertex_request_labels` value left in an instance's
  configuration is ignored: Instance settings no longer shows it, `agnes admin config apply` skips it in
  a file (a file holding nothing else now ends with exit code 0, as for every retired key), and
  `POST /api/admin/server-config` answers `422 retired_key` when it is sent with a value
  other than `null` (`null` removes the leftover). `POST /auth/llm/provision` keeps its request and
  response and no longer writes the key.
