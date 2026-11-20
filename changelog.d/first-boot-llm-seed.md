### Added
- **A new instance can start with its LLM already set.** The `customer-instance` Terraform module
  takes `instance_slug` and `llm_vertex` on `prod_instance` and each `dev_instances` entry and
  writes `instance.slug`, `ai` and `chat.llm` (and `chat.enabled` when asked) into the first-boot
  `instance.yaml`, the settings `POST /auth/llm/provision` stores, so a later call asking for the
  same values changes nothing and needs no restart. `llm_vertex.chat_enabled = true` is accepted
  only beside `chat_provider = "docker"`; the VM still needs permission to call Vertex in that
  project. Unset, these inputs add nothing, and they are written only when the overlay file does
  not exist yet.
