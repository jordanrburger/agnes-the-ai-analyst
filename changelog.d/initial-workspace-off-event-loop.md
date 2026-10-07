### Fixed

- Loading the connector manifest for `agnes init` / `agnes update` (`/api/connectors/manifest`, `/params` and the connector prompt) no longer stalls other requests: the seed-file walk now runs off the request loop.
