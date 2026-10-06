### Internal
- Groundwork for supporting more than one coding client: a single client
  definition shared by the web app and the CLI (`src/clients.py`), a client
  adapter protocol with a registry and a TOML table editor (`cli/clients/`),
  a hidden `agnes hook <event> --client <id>` entry point, and a workspace
  manifest library. Nothing uses them yet, so behaviour is unchanged. Design:
  `docs/superpowers/specs/2026-09-30-multi-client-codex-support-design.md`.
