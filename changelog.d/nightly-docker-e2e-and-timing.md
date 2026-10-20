### Changed
- The docker chat provider now refuses to start without a sandbox network (`chat.docker_network`). Sandbox discovery, the orphan-sandbox sweep and `docker_max_total_sandboxes` only count containers on that network, so an empty value used to switch all three off without any error. The setting already defaults to `agnes-apps`, so existing configurations are unaffected.

### Internal
- The zero-width-space scaling test stays within the 1 MiB SQL size cap. The cap counts UTF-8 bytes, so its previous one million characters were 3 MB, an input no query can submit.
