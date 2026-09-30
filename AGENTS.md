# AGENTS.md

Agent instructions for this repository live in **[`CLAUDE.md`](CLAUDE.md)** — read it first.

`CLAUDE.md` is the entry point for any AI coding agent working here, not just Claude Code: the rules every code change follows, each with the check that enforces it, and a map from every area of the codebase to the document or skill that owns its rules. Those documents are plain Markdown; the Claude Code hooks, agents and skills under `.claude/` are conveniences, and the checks run without them.

Three rules apply to every change and are blocking in review ([`CLAUDE.md` → "Rules every code change follows"](CLAUDE.md#rules-every-code-change-follows)):

- **On-prem parity.** Agnes runs on the managed cloud fleet and on a customer's own infrastructure from the same code. A new dependency on a cloud provider's own service — Secret Manager, a native GCS/S3/Blob client, a managed queue, Cloud Logging, KMS, the metadata server, a `google.cloud.*`/`boto3`/`azure.*` import outside a data connector — needs explicit approval before you write it, and the PR says whether on-prem runs the same code path, an alternative behind the same interface, or goes without the feature by design. Stop and ask. Full rule: [`CONTRIBUTING.md` → "Cloud-agnostic by default"](CONTRIBUTING.md#cloud-agnostic-by-default--on-prem-parity).
- **No comments in code.** Added or changed lines carry no comments, `TODO`s or commented-out code; the why goes in the PR description. Runtime-consumed docstrings (OpenAPI, MCP tool descriptions, CLI help) and tool directives (`# noqa`, `# type: ignore[...]`) are not comments. Full rule: [`CONTRIBUTING.md` → "No comments in code"](CONTRIBUTING.md#no-comments-in-code).
- **Configuration values and secrets.** A setting is an `instance.yaml` key an admin edits in `/admin/server-config`, a secret is a vault row set through a write-only admin endpoint, and both are read on every call. No new environment variable, Terraform variable, Secret Manager entry or `.env` line — an admin changes the value on a running instance with no restart. Full rule: [`docs/CONFIGURATION.md` → "Adding a configuration value or secret"](docs/CONFIGURATION.md#adding-a-configuration-value-or-secret).

Existing code is not precedent: a neighbour that breaks one of these rules is the thing to migrate, not the pattern to copy, and every common need has one paved path — see [`REVIEW.md` → Paved paths](REVIEW.md#4-paved-paths). A mistake corrected a second time is fixed in structure (a type, a guard in CI), not in another paragraph of prose — [`CONTRIBUTING.md` → "A repeated mistake is fixed in structure"](CONTRIBUTING.md#a-repeated-mistake-is-fixed-in-structure-not-in-prose).

What reviewers check, including Devin Review: [`REVIEW.md`](REVIEW.md). Full documentation index: [`docs/README.md`](docs/README.md).
