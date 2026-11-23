### Added
- **`agnes workflow update --ops` saves a few edits without rewriting the file.** It applies the edit operations to
  `--base-version` as `edit-preview` shows and saves the result only when every operation applies and it is valid.
  `edit-preview --help` and `agnes workflow dsl --json` (`editor.operations`) describe every operation.
- **The workflow list takes filters:** `agnes workflow list --query`, `--active` or `--not-active`, and `--mine`;
  the same in `GET /api/workflows` and MCP `workflow_list`.
- **Readiness says when a fix belongs in the definition** (`fix_in_definition`), and the CLI names the terminal
  way next to the designer link.

### Fixed
- **An admin with the token `agnes auth login` stores is told why instance workflows are out of reach,** with the
  way to a full-surface token, instead of "only an admin creates an instance workflow" or "not found".
- **Starting a run of an instance workflow whose job grant was revoked is refused up front,** with the reason in
  words, instead of a run that fails at its step with a bare code; a failed job step also says why in words.
- **`agnes workflow validate --instance` warns when `budget.usd` is missing,** which readiness needs before
  activation.
- **`agnes workflow show` names the owner, the active version and whether the workflow is in the trash;** `deputy
  list` and `handover` name people by email; a run started again with the same `--key` says it was already started;
  `reply-mailbox check` says in words whether a mailbox is set; a not-found error says what to do next.
- **The workflow MCP tools:** `workflow_tasks` names the workflow, `workflow_deputy_set` returns the deputy's name and
  email, `workflow_consent_request` tells someone who can open the workflow that it asks them for nothing, and a wrong
  `outcome` in `workflow_reconcile` is refused in words.
- **The CLI no longer crashes with "internal CLI error (AttributeError)"** when it is reinstalled while a command
  runs.
