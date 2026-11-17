### Added
- **Vertex billing labels per instance.** With the `vertex_request_labels` switch on, every Claude call
  an instance sends to Google Vertex AI carries the labels `agnes_instance` and `agnes_workload`, plus any
  static labels set in `ai.vertex.request_labels`, so the Cloud Billing export splits the spend of one
  shared Vertex project per instance and per kind of work. Gemini calls on Vertex carry the same labels.
  Off by default; instances on an Anthropic key or a gateway are unchanged.
