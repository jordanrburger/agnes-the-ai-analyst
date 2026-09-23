### Internal
- The frontend under `web/` is now checked in CI: a `web` job runs lint, formatting, type-check, unit tests and the production build on every push, and fails if the generated API types or route tree differ from what is committed. It is part of the single required `test` status check, so a frontend regression blocks a merge the same way a backend one does.
- The Docker image builds the SPA bundle from source in its own stage instead of expecting a committed build, so the runtime never depends on whatever happened to be in a developer's working tree.
