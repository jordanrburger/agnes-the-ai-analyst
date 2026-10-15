### Fixed
- Chat on Vertex AI no longer sends one refused request per turn on models that take per-turn effort directives (`claude-opus-5-5`): the broker moves a message-level `output_config` to the request's top level, which Vertex accepts, so the configured effort is kept instead of being dropped on retry.
