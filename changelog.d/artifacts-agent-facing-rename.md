### Fixed
- Artifacts reader host: `/context` and `/llms.txt` now say "artifact(s)"
  instead of the old "publication(s)" name, and `/context` lists the full
  contribute surface (main-origin API, `X-Publication-Guest`/
  `X-Publication-Password` headers, the `artifact_*` MCP tools, the
  `agnes artifact ...` CLI, the `artifact-publisher` skill, and the
  operating rules an assistant should follow before writing a version).
- The reader menu's "Share with an AI assistant" panel now names both
  `/context` and `/llms.txt` explicitly, with a one-line explanation of what
  each is for.
