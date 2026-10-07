### Fixed

- The server no longer freezes for several seconds whenever an analyst's `agnes init` / `agnes update` fetches the initial workspace or connector parameters: walking and zipping the workspace template now runs off the request loop, so other users' pages and health checks keep answering meanwhile.
