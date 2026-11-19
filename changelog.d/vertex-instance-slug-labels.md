### Added
- **Instance slug, and more Vertex billing labels.** A new setting, **Instance slug** (`instance.slug`), names the
  instance in Vertex billing labels as `agnes_instance`, without depending on product events or the ops export.
  With `features.vertex_request_labels` on, Vertex calls also carry `agnes_hostname` (the host of the public URL)
  and, on Google Cloud, `gcp_project_id` and `gcp_project_number`; an instance outside Google Cloud sends no
  `gcp_*` labels. `POST /auth/llm/provision` accepts `instance_slug` to set it. See
  [Admin guide](/documentation/admin-guide).
