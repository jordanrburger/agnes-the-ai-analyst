### Added
- **A new instance can start with its LLM already set.** The `customer-instance` Terraform module
  takes `instance_slug` and `llm_vertex` on `prod_instance` and each `dev_instances` entry and
  writes `instance.slug`, `ai` and `chat.llm` (and `chat.enabled` when asked) into the first-boot
  `instance.yaml`, the same sections `POST /auth/llm/provision` stores. A new instance then answers
  its first chat without that call and the restart it needs. Unset, nothing changes, and an
  existing `instance.yaml` is never touched.
