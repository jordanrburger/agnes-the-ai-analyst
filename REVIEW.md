# REVIEW.md

Review instructions for automated PR reviewers (Devin Review reads this file on
every pull request) and for humans. The project conventions live in
[`CLAUDE.md`](CLAUDE.md) and the change-safety sync-map in
[`CONTRIBUTING.md`](CONTRIBUTING.md); this file names the rules a review must
check on every diff and what counts as a violation.

Report every violation below as a **bug**, with the `file:line` of the added
line. Each one blocks the merge. Judge only lines the pull request adds or
changes — never flag code the diff does not touch.

## 1. No comments in code

**Rule.** Added or changed lines carry no comments. Code must explain itself
through names and structure; the why belongs in the PR description.
Full text: [`CLAUDE.md` → "No comments in code"](CLAUDE.md#no-comments-in-code).

**Flag:**

- a new comment line or trailing comment in any language — Python (`#`),
  TypeScript/JavaScript (`//`, `/* */`), shell, SQL (`--`), Dockerfile,
  workflow YAML, Terraform, HTML/Jinja (`<!-- -->`, `{# #}`), CSS — tests
  included;
- a new `TODO`, `FIXME`, `XXX` or `HACK` marker;
- commented-out code;
- a new docstring on a private helper, a module or a class that restates what
  the code says;
- an existing comment the diff extends or rewrites instead of deleting it.

**Do not flag:**

- a docstring the program consumes at runtime: a FastAPI route handler or
  Pydantic model (it becomes the OpenAPI description), an MCP tool function
  (its description for agents), a Typer or Click command (its `--help` text);
- tool directives: `# noqa: <code>`, `# type: ignore[<code>]`,
  `# pragma: no cover`, `# nosec`, `// eslint-disable-next-line <rule>`,
  `@ts-expect-error`, a shebang, an `SPDX-License-Identifier` header;
- `#`, `//` or `--` inside a string literal, URL or regular expression;
- Markdown files and other prose documentation.

## 2. On-prem parity — no unapproved cloud-provider dependency

**Rule.** The same code runs on the managed cloud fleet and on a customer's own
infrastructure with no cloud account. A new dependency on a cloud provider's
own service needs explicit approval, and the PR description must state how
on-prem gets the feature: the same code path through a portable seam (the
default), an on-prem alternative behind the same interface, or deliberately
unavailable on-prem with a clean failure.
Full text: [`CLAUDE.md` → "Cloud-agnostic by default — on-prem parity"](CLAUDE.md#cloud-agnostic-by-default--on-prem-parity).

**Flag** when the PR description does not name the approval and the on-prem
outcome:

- a new `google-cloud-*`, `google-api-python-client`, `boto3`/`botocore`,
  `azure-*` or other provider SDK in `pyproject.toml`, or a new import of one
  (`google.cloud`, `googleapiclient`, `boto3`, `azure.`) outside `connectors/`;
- a call to a provider's managed service from application code: Secret
  Manager, KMS, Cloud Storage/S3/Blob through a native client, Pub/Sub/SQS or
  another managed queue, Cloud Logging/Monitoring, Vertex AI or Bedrock as the
  only model path;
- the instance metadata server (`metadata.google.internal`, `169.254.169.254`)
  or a managed identity used for anything other than a data connector;
- code that branches on the hosting environment ("running on GCP", a project
  ID, a cloud-only environment variable) to decide whether a feature works;
- a feature marked unavailable on-prem that fails with an unhandled error
  instead of a clean, explained refusal, or that is missing from
  `docs/on-prem-deployment.md` Appendix B;
- a new outbound network destination missing from
  `docs/on-prem-deployment.md` Appendix A.

**Do not flag:**

- `src/object_store.py` (the S3-compatible object-store seam) and its callers;
- `connectors/llm/` (the provider-agnostic model client) and its providers;
- a data-source connector under `connectors/<name>/` (BigQuery, Snowflake,
  Databricks, Keboola, …) using that source's SDK — the customer chooses to
  connect it;
- Terraform under `infra/`, which is the managed-cloud deployment path.

## 3. Configuration values and secrets are runtime-resolved

**Rule.** A new setting is a key in `instance.yaml`, read with
`get_value("section", "key", default=...)` inside the function that uses it on
every call, and editable in `/admin/server-config` (declared in
`app/api/admin.py` `_KNOWN_FIELDS`). A new secret is a `system_secrets` vault
row named `<feature>/<name>`, read with `system_secrets_repo().get(...)` on
every call and set through a write-only admin endpoint (`require_admin`, value
never returned or audited). An admin changes either on a running instance with
no restart.
Full text: [`CLAUDE.md` → "New configuration values and secrets"](CLAUDE.md#new-configuration-values-and-secrets--runtime-resolved-no-restart).

**Flag:**

- a new `os.environ.get(...)`, `os.getenv(...)` or `os.environ[...]` read of a
  setting or secret in `app/`, `src/`, `services/` or `connectors/`, including
  the `os.environ.get(X) or get_value(...)` override pair;
- a new line in `config/.env.template`, a new Terraform variable,
  `runtime_secret_env` entry, GCP Secret Manager entry or fleet `tfvars` field
  that feeds an application setting;
- a secret stored in `instance.yaml`, a `${VAR}` reference, or a `*_env` field
  holding the name of an environment variable;
- a value read once — at import, into a module-level constant, in
  `create_app()`, or behind `lru_cache` — so changing it needs a restart;
- a new on/off/mode knob that is not a `Switch` in `app/switches.py`.

**Do not flag:** the tier-0 bootstrap values the store itself needs before it
can open — `DATA_DIR`, `STATE_DIR`, `CONFIG_DIR`, `DATABASE_URL`,
`AGNES_VAULT_KEY`, `AGNES_OAUTH_ENC_KEY`, `AGNES_ROLE`, `AGNES_WORKER_LANES`,
`AGNES_COORDINATION_BACKEND`, `AGNES_REDIS_URL`, `JWT_SECRET_KEY`,
`SESSION_SECRET`, `AGNES_BOOTSTRAP_TOKEN` — when the PR description says why a
new one cannot live in the store; an existing value keeping the sources it
already has; environment reads in `cli/` (the analyst's laptop) and `tests/`.
