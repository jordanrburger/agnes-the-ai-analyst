### Fixed
- **CLI refusals read as a sentence, not a bare code or a raw structure.** `agnes semantic-model`, `agnes mcp my-secret`, `agnes chat` and `agnes agent task` print a server refusal through the shared error renderer, and a refusal shaped `{error, message}` (for example a query the server cannot parse) is no longer printed as a Python dict. The switch-off and not-found codes `agent_conversations_disabled`, `conversation_not_found`, `feature_disabled` and `studio_disabled` carry a next step. `agnes collections create --json` prints `{error, message}` on a refusal.
- **`agnes admin sharepoint facts reset` and `facts-prune-excluded` print the server's hint**, such as the `graph.enabled` switch to turn on.
- **`agnes admin mcp source materialize` no longer says a run was triggered when there was nothing to run.** It prints the server's note and exits non-zero.
- **Linking a file outside `outputs/` says only files under `outputs/` can be linked**, instead of suggesting the file is missing or too large.
- **`POST /api/v2/scan` and `/api/v2/scan/estimate` with a malformed request name the field** (`table_id: Field required`) instead of returning raw validation text.
- **`agnes agent <command> <agent id>` reads the agent by id**, so an admin reaches an agent another person owns.
