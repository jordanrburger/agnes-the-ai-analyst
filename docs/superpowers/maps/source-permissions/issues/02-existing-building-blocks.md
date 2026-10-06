# 02 — What does Agnes already have to build on?

Type: research
Status: resolved
Blocked by: —

## Question

Inventory the identity bridge, per-user credential storage, per-source credential holding, mirrored-ACL machinery and authorization helpers that exist today, with the places a per-user secret would leak.

## Answer

Verified against `main` @ `442d4eb1b` (2026-09-30).

**Identity bridge.** `user_external_identities` (`src/models/sso.py:55-90`) stores one Entra identity per user (`subject` = `oid`, `tenant_id` = `tid`), written only by the runtime SSO provider (`app/auth/providers/sso.py:267-309`). No Google subject, no Snowflake/Databricks/BigQuery principal mapping. Google group sync is keyless DWD, groups named by Workspace email, `source='google_sync'`, filtered by `AGNES_GOOGLE_GROUP_PREFIX`, re-synced every 15 min (`app/auth/group_sync.py`, `app/auth/group_resync.py`). Microsoft group sync reads `/me/transitiveMemberOf` once with the login token and discards it (`app/auth/microsoft_group_sync.py:99`), groups `entra:<oid>` (`src/entra_identity.py:21-26`) — the same key the SharePoint mirror uses. SharePoint resolves members **by email** (`connectors/sharepoint/acl_sync.py:1067-1088`) although `oid` is available.

**Per-user delegated credentials.** Only for MCP sources: outbound OAuth (`connectors/mcp/oauth_client.py`, PKCE, discovery, refresh), connect state (`app/auth/oauth_connect_state.py`), tokens Fernet-encrypted with `AGNES_VAULT_KEY` in `mcp_user_oauth_tokens` (`src/repositories/mcp_user_oauth_tokens*.py`), refresh under lock + lease + cooldown (`connectors/mcp/client.py:362-500`), `auth_method='oauth'` ⇒ per-user, **no shared fallback** (`client.py:364-371`, spec `2026-07-13-per-user-mcp-credential-fail-closed-design.md`). This is the pattern to generalise. No stored Google or Graph user token; Keboola's login token is exchanged for a *shared* project PAT.

**Per-source data-read credentials.** One service identity per instance or connection everywhere: BigQuery (ADC → vault SA JSON → GCE metadata; process-wide token cache `connectors/bigquery/auth.py:46`), Snowflake (key-pair user + configured role, `connectors/snowflake/settings.py:209-263`), Databricks (service PAT, "can typically read the entire workspace" — `connectors/databricks/remote.py:246`; no M2M flow despite the docstring), Keboola (per-connection token), SharePoint (app-only certificate, `connectors/sharepoint/graph_client.py`). Only MCP passes per-user credentials, per call, over HTTP.

**Where a per-user secret would leak today:** the singleton analytics connection and its cursors (`src/db.py:2726`), the per-call read-only open of the same file (`src/db.py:3248`, secrets are shared per database instance — measured), the long-lived DuckLake reader handing out cursors (`src/ducklake_session.py:140,517-553`), the recycled BigQuery `:memory:` session pool (`connectors/bigquery/access.py:538-617`), the process-wide BigQuery token cache, and `_remote_attach` replay (resolved per source, not per caller). Per-caller-safe seams: MCP HTTP headers and a fresh `:memory:` connection.

**Mirrored ACL.** SharePoint only (`connectors/sharepoint/acl_sync.py`, `ingest_gate.py`): Entra groups expanded transitively, broken inheritance → permission-zone collections, unique-permission files excluded, `must_not` suspends grants after `acl_max_stale_hours` (default 72, `:1199-1239`), grant source `sharepoint_acl_sync` non-revocable (`src/grant_sources.py:115-135`). Permission unit is the collection; no item grain (`docs/unstructured-data-permissions.md`).

**Intersections that already exist:** `AgentPrincipal` owner ∩ agent scope (`src/agent_scope_intersection.py`), delegation under the original caller, data-app `viewer` identity owner ∩ viewer (`app/auth/data_app_viewer.py`, `src/grant_intersection.py:56`), artifacts `viewer` mode vs `shared` service user (`src/artifacts/live_data.py:7-15`). Table access policies bind `$user_email/$user_id/$user_groups` on `remote`/`server_only` tables only (`src/access_policy.py`).

**Decision point:** none single — checks are per surface via `src/rbac.py`, `app/auth/access.py`, `src/access_policy.py` (see 03).
