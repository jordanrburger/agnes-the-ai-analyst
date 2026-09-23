### Internal
- **Documentation audit: every checkable claim in the living docs was verified
  against the code and the stale ones corrected.** Wrong paths (the Jira webhook
  receiver is `app/api/jira_webhooks.py`, not `connectors/jira/webhook.py`),
  retired routes and flags (`/api/jira/webhook`, `--source-query`, `--schedule`,
  `agnes init --no-claude-md`, `/admin/initial-workspace`), renamed CLI groups
  (`agnes admin telemetry`, `agnes admin semantic source`), stale defaults and
  ids (schema version 124, migrations `0105`/`0120`, `/me/transitiveMemberOf`
  group sync, per-request Caddy access logs), contradictions with the code's
  own behaviour (`tag-release.yml` fires automatically, the image installs from
  `uv.lock`, `audit_log` has a daily retention job, `is_system` retired in
  `0098`, `prompt_version` is part of the facets cache key) and broken links,
  across `CLAUDE.md`, `README.md`, `ARCHITECTURE.md`, `SECURITY.md`, `docs/`,
  connector READMEs, `dev_docs/` and the `.claude/` dev-agent kit. No behaviour change beyond the two `Fixed` items below.

### Fixed
- **`admin_elevation_resumed` is now a cataloged audit action.** `app/api/me.py`
  emitted it alongside `admin_elevation_paused`, but only the latter was in
  `src/audit_events.py`'s `CATALOG`, so the resume half of an admin's
  elevation toggle was an unregistered action string.
- **The app imports again on Python 3.11, the floor `pyproject.toml` still
  declares.** `connectors/llm/deadline.py` used PEP 695 generic syntax
  (`def f[T](…)`, 3.12+); it is spelled with a `TypeVar` until the floor moves.
