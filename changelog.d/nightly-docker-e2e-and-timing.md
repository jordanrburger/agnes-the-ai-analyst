### Changed
- The docker chat provider now refuses to start without a sandbox network (`chat.docker_network`). Sandbox discovery, the orphan-sandbox sweep and `docker_max_total_sandboxes` only count containers on that network, so an empty value used to switch all three off without any error. The setting already defaults to `agnes-apps`, so existing configurations are unaffected.

### Internal
- The Docker daemon tests run their sandboxes on a dedicated network they create and remove, and the SQL-scanner timing tests check linear scaling up to the 1 MiB SQL cap instead of an absolute wall-clock limit that one slow CI moment could exceed.
