### Fixed
- Chat on Vertex AI no longer sends a first request that Vertex refuses on models that think adaptively (`claude-opus-5-5`): the broker removes the `display` and `block_binding` fields that Vertex does not accept from the request's `thinking` setting, so the turn answers on the first try instead of after a refused call and a retry.
