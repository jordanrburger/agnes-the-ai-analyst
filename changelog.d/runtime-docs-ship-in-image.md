### Fixed
- **The API reference and the marketplace format guide render on a deployed
  instance again.** `/documentation/api`, the MCP `documentation_api` tool and
  `/marketplace/format-guide` read their Markdown from `docs/`, which the
  image's `.dockerignore` excluded wholesale, so every containerized instance
  showed "API reference unavailable" / "Format guide unavailable" instead.
  Both files now ship in the image. `agnes docs api` had the same symptom for
  a different reason — the installed CLI wheel carries no `docs/` — and now
  reads a copy packaged into the wheel. A guard fails CI when server code
  reads a `docs/` file the image would leave out, or when the wheel stops
  packaging the CLI's copy.
