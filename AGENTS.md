# AGENTS.md

Agent instructions for this repository live in **[`CLAUDE.md`](CLAUDE.md)** — read it first.

`CLAUDE.md` is the entry point for any AI coding agent working here, not just Claude Code: the hard rules that apply everywhere, each with the check that enforces it, and a map from every area of the codebase to the document or skill that owns its rules. Those documents are plain Markdown; the Claude Code hooks, agents and skills under `.claude/` are conveniences, and the checks run without them.

**Adding a configuration value or a secret?** Read [`docs/CONFIGURATION.md` → "Adding a configuration value or secret"](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret) before writing any code. In short: a setting is an `instance.yaml` key an admin edits in `/admin/server-config`, a secret is a vault row set through a write-only admin endpoint, and both are read on every call, so an admin changes them on a running instance without a restart.

Full documentation index: [`docs/README.md`](docs/README.md).
