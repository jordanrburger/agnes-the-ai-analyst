# AGENTS.md

Agent instructions for this repository live in **[`CLAUDE.md`](CLAUDE.md)** — read it first.

`CLAUDE.md` is the single source of truth for any AI coding agent working here (not just Claude Code): project structure, the `extract.duckdb` architecture, the data-querying agent rails, and the project conventions — release process, changelog discipline, vendor-agnostic OSS rules, and commit/PR etiquette.

**Adding a configuration value or a secret?** Read [`CLAUDE.md` → "New configuration values and secrets"](CLAUDE.md#new-configuration-values-and-secrets--runtime-resolved-no-restart) before writing any code. In short: a setting is an `instance.yaml` key an admin edits in `/admin/server-config`, a secret is a vault row set through a write-only admin endpoint, and both are read on every call. No new environment variable, Terraform variable, Secret Manager entry or `.env` line — an admin changes the value on a running instance with no restart.

Full documentation index: [`docs/README.md`](docs/README.md).
