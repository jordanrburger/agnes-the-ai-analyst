### Fixed
- On a local instance whose Artifacts reader host is a `*.localhost` name, reader links and the sign-in handoff now keep the scheme and port of `server.public_url` (for example `http://artifacts.localhost:9100`) instead of `https://artifacts.localhost`, which nothing served, so the reader host opens in a browser. Any other reader host still always gets `https://<host>` with no port.
