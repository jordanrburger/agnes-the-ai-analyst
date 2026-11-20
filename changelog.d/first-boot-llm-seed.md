### Added
- **A new instance can start with its LLM already set.** The `customer-instance` Terraform module
  takes `instance_slug` and `llm_vertex` on `prod_instance` and each `dev_instances` entry and
  writes `instance.slug`, `ai` and `chat.llm` (and `chat.enabled` when asked) into the first-boot
  `instance.yaml`, the same sections `POST /auth/llm/provision` stores. A new instance then answers
  its first chat without that call and the restart it needs, given `llm_vertex.chat_enabled = true`
  and a chat runtime on the VM. Unset,
  these inputs add nothing, and they are written only when the overlay file does not exist yet.
