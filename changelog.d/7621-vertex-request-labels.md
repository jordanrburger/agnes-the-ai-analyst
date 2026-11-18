### Added
- **Vertex billing labels per instance.** With the `vertex_request_labels` switch on, every Claude call
  an instance sends to Google Vertex AI carries the label `agnes_instance` (from
  `ai.vertex.request_labels.agnes_instance`, else `instance.slug`, else `product_events.instance_slug`,
  else a non-loopback public URL host; set `instance.slug` before instances share a project),
  `agnes_workload` when the call has a workload, `agnes_hostname`, `gcp_project_id` and
  `gcp_project_number`, and any static labels set in `ai.vertex.request_labels`, so the Cloud Billing export splits the spend of one shared Vertex
  project per instance and per kind of work. Claude calls also send the labels as observability headers,
  so Vertex's inference request log shows tokens per instance within about a minute. Gemini calls through
  the Vertex SDK carry the same labels; chat models on Vertex's OpenAI-compatible endpoint are not
  labelled. Off by default; instances on an Anthropic key or a gateway are unchanged.
