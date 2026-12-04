"""Agent credential vault — `/api/v1/agents/{agent_id}/credentials*`.

§A of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
An agent can hold credentials of its own — a bot token for an MCP source, a
token for a git host — so an unattended run acts under the agent's identity
instead of borrowing its owner's. The forward seam that uses them is
``connectors.mcp.client.resolve_source_credential``; this module is only the
management surface.

Routes (all Postgres-only — a DuckDB-backed instance answers the typed
``501 requires_postgres_backend``):

- ``GET    /{agent_id}/credentials`` — owner or admin (session token or user
  PAT). Metadata only: kind, ref, label, config, created/updated at/by.
- ``PUT    /{agent_id}/credentials/{kind}/{ref}`` — owner, session token.
  Body ``{value, config?}``; ``204``. Store or rotate.
- ``DELETE /{agent_id}/credentials/{kind}/{ref}`` — owner, session token.
  ``204`` / ``404``.

**The value never comes back** — not in a response, not in a log line, not
in an audit row. Rotation is write-only.

**Human-witnessed only.** Every route refuses a restricted principal (an
agent-session token), a view-as session, and any token that
carries a ``chat_session_id`` claim — the plain owner JWT the secret broker
mints for a passthrough agent's sandbox passes ``require_session_token``, so
without that last check an agent could write (or enumerate) its own
credentials through a brokered replay. There is deliberately no MCP tool.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.api.agents_admin import _err, _load_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from app.auth.human_witnessed import deny_non_human
from app.secrets_vault import VaultKeyNotConfiguredError
from src import github_app
from src.agent_credentials import (
    BINDING_KINDS,
    BINDING_MCP_SOURCE,
    GIT_CREDENTIAL_HOSTS,
    GITHUB_APP_CONFIG_KEY,
    validate_allowed_repos,
    validate_github_app,
)
from src.audit_helpers import log_safe
from src.repositories import agent_credentials_repo, mcp_sources_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agent-credentials"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

#: A credential is a token, not a document. Generous for a PEM-armoured key
#: or a long JWT, small enough that the table cannot be used as a blob store.
MAX_CREDENTIAL_VALUE_CHARS = 16 * 1024

#: ``auth_method`` values whose credential is a pasted secret the MCP client
#: sends as ``Authorization`` — the only ones an agent credential can stand in
#: for. ``oauth`` has its own refresh flow keyed on a user; ``none`` sends
#: nothing.
_SECRET_AUTH_METHODS = frozenset({"bearer", "basic"})


class SetCredentialBody(BaseModel):
    value: str
    config: dict[str, Any] | None = None


class CredentialBindingOut(BaseModel):
    """One credential binding's metadata — never its value."""

    kind: str
    ref: str
    label: str
    config: dict[str, Any]
    created_at: str | None
    created_by: str
    updated_at: str | None
    updated_by: str


class CredentialListResponse(BaseModel):
    data: list[CredentialBindingOut]


def _deny_non_human(user: Any, request: Request) -> None:
    """Refuse every credential that is not a human at a keyboard — see the
    module docstring and ``app.auth.human_witnessed``."""
    deny_non_human(user, request, what="Agent credentials are")


def _require_secret_source(source: dict[str, Any] | None) -> dict[str, Any]:
    if source is None:
        raise _err(404, "mcp_source_not_found", "MCP source not found")
    auth_method = (source.get("auth_method") or "").lower()
    if auth_method == "oauth":
        raise _err(
            409,
            "oauth_source_not_supported",
            "OAuth MCP sources authenticate per user; an agent credential cannot stand in for one",
        )
    if auth_method not in _SECRET_AUTH_METHODS:
        raise _err(
            409,
            "source_auth_method_not_supported",
            "This MCP source does not authenticate with a bearer or basic credential",
        )
    return source


def _require_same_source(seen: dict[str, Any], source: dict[str, Any] | None) -> None:
    current = _require_secret_source(source)
    if any((current.get(key) or "") != (seen.get(key) or "") for key in ("transport", "url", "auth_method")):
        raise _err(
            409,
            "mcp_source_changed",
            "The MCP source's address or sign-in method changed while the credential was being saved; "
            "check the source and save the credential again",
        )


def _validate_mcp_source(agent: dict[str, Any], ref: str, config: dict[str, Any] | None) -> dict[str, Any]:
    source = _require_secret_source(mcp_sources_repo().get(ref))
    from app.api.mcp_policy import CallerAuthority, connection_scope_ids

    reachable = connection_scope_ids(CallerAuthority(user_id=agent.get("owner_user_id"), agent_id=agent["id"]))
    if reachable is not None and ref not in reachable:
        raise _err(
            409,
            "source_not_in_agent_scope",
            "The agent's connection scope does not include this MCP source; add it to the agent's scope first",
        )
    if config:
        raise _err(422, "invalid_config", "An MCP source credential takes no config")
    return source


def _validate_git(ref: str, config: dict[str, Any] | None, value: str) -> dict[str, Any]:
    if ref not in GIT_CREDENTIAL_HOSTS:
        raise _err(
            422,
            "unknown_git_host",
            f"Unknown git host {ref!r}; supported: {', '.join(sorted(GIT_CREDENTIAL_HOSTS))}",
        )
    config = config or {}
    extra = set(config) - {"allowed_repos", GITHUB_APP_CONFIG_KEY}
    if extra:
        raise _err(422, "invalid_config", f"Unknown config keys: {', '.join(sorted(extra))}")
    try:
        repos = validate_allowed_repos(config.get("allowed_repos"))
    except ValueError as exc:
        raise _err(422, "invalid_config", str(exc)) from exc
    if GITHUB_APP_CONFIG_KEY not in config:
        return {"allowed_repos": repos}
    from app.switches import switch_value

    if not switch_value("agent_git_github_app"):
        raise _err(
            409,
            "github_app_credentials_disabled",
            "GitHub App credentials are not enabled on this instance (features.agent_git_github_app)",
        )
    try:
        app = validate_github_app(config[GITHUB_APP_CONFIG_KEY], value)
    except ValueError as exc:
        raise _err(422, "invalid_config", str(exc)) from exc
    return {"allowed_repos": repos, GITHUB_APP_CONFIG_KEY: app}


_GITHUB_APP_CHECK_ERRORS = {
    github_app.AUTH_FAILED: (
        422,
        "github_app_auth_failed",
        "GitHub refused this App ID and private key; check both belong to the same App",
    ),
    github_app.NOT_INSTALLED: (
        422,
        "github_app_not_installed",
        (
            "The App has no installation with this ID. Install the App on the repository owner first ({install}), "
            "then use the installation ID from its settings URL"
        ),
    ),
    github_app.UNAVAILABLE: (502, "github_unavailable", "GitHub could not be reached to check the App; try again"),
    github_app.REJECTED: (502, "github_app_check_failed", "GitHub refused to describe the App or its installation"),
}


async def _check_github_app(config: dict[str, Any], private_key: str) -> None:
    app = config[GITHUB_APP_CONFIG_KEY]
    app_id = str(app["app_id"])
    install = "https://github.com/apps/<app>/installations/new"
    try:
        install = github_app.install_url(await github_app.app_slug(app_id, private_key))
        account = await github_app.installation_account(app_id, private_key, int(app["installation_id"]))
    except github_app.GitHubAppError as exc:
        status, code, message = _GITHUB_APP_CHECK_ERRORS.get(exc.code, _GITHUB_APP_CHECK_ERRORS[github_app.REJECTED])
        raise _err(status, code, message.format(install=install)) from exc
    owners = sorted(
        {r.split("/", 1)[0] for r in config["allowed_repos"] if r.split("/", 1)[0].lower() != account.lower()}
    )
    if owners:
        raise _err(
            422,
            "github_app_owner_mismatch",
            f"The installation belongs to {account}; allowed_repos names {', '.join(owners)}. "
            f"Install the App on that owner ({install}) and store one credential per installation",
        )


def _label(row: dict[str, Any], source_names: dict[str, str]) -> str:
    if row["kind"] == BINDING_MCP_SOURCE:
        return source_names.get(row["ref"]) or row["ref"]
    return row["ref"]


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else value


@router.get("/{agent_id}/credentials", response_model=CredentialListResponse)
async def list_agent_credentials(
    agent_id: str,
    request: Request,
    user: dict = Depends(require_session_or_user_pat()),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The agent's credential bindings — metadata only, never a value.

    Owner or admin; a grantee 404s like any stranger (a share conveys use of
    the agent, never a view of what it authenticates with)."""
    _deny_non_human(user, request)
    repo = agent_credentials_repo()  # typed 501 on DuckDB before anything else
    _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    from src.wallet.access_classify import purchased_source_ids

    purchased = purchased_source_ids()
    rows = [r for r in repo.list_for_agent(agent_id) if not (r["kind"] == BINDING_MCP_SOURCE and r["ref"] in purchased)]
    source_names: dict[str, str] = {}
    for r in rows:
        if r["kind"] == BINDING_MCP_SOURCE and r["ref"] not in source_names:
            src = mcp_sources_repo().get(r["ref"])
            source_names[r["ref"]] = (src or {}).get("name") or r["ref"]
    log_safe(
        user_id=user["id"],
        action="agent.credential.read",
        resource=f"agent:{agent_id}",
        params={"count": len(rows)},
    )
    return {
        "data": [
            {
                "kind": r["kind"],
                "ref": r["ref"],
                "label": _label(r, source_names),
                "config": r["config"],
                "created_at": _iso(r["created_at"]),
                "created_by": r["created_by"],
                "updated_at": _iso(r["updated_at"]),
                "updated_by": r["updated_by"] or r["created_by"],
            }
            for r in rows
        ]
    }


@router.put("/{agent_id}/credentials/{kind}/{ref}", status_code=204)
async def set_agent_credential(
    agent_id: str,
    kind: str,
    ref: str,
    body: SetCredentialBody,
    request: Request,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> None:
    """Store or rotate one credential. Owner only, interactive session only."""
    _deny_non_human(user, request)
    repo = agent_credentials_repo()
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    if kind not in BINDING_KINDS:
        raise _err(422, "unknown_binding_kind", f"kind must be one of {', '.join(BINDING_KINDS)}")
    if not body.value:
        raise _err(422, "value_required", "A credential value is required")
    if len(body.value) > MAX_CREDENTIAL_VALUE_CHARS:
        raise _err(422, "value_too_long", f"A credential value may be at most {MAX_CREDENTIAL_VALUE_CHARS} characters")
    if kind == BINDING_MCP_SOURCE:
        from app.api.mcp_policy import refuse_purchased_access_source

        refuse_purchased_access_source(ref, user_id=user["id"], surface="agent_credential")
        seen = await asyncio.to_thread(_validate_mcp_source, agent, ref, body.config)
        accept_source = functools.partial(_require_same_source, seen)
        config: dict[str, Any] = {}
    else:
        accept_source = None
        config = _validate_git(ref, body.config, body.value)
        if GITHUB_APP_CONFIG_KEY in config:
            await _check_github_app(config, body.value)
    try:
        await asyncio.to_thread(
            repo.upsert,
            agent_id,
            kind,
            ref,
            body.value,
            config=config,
            actor_id=user["id"],
            accept_source=accept_source,
        )
    except VaultKeyNotConfiguredError as exc:
        raise _err(
            409,
            "vault_key_not_configured",
            "Set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    # NEVER the value — the audit row names the binding, not what it holds.
    log_safe(
        user_id=user["id"],
        action="agent.credential.set",
        resource=f"agent:{agent_id}",
        params={"kind": kind, "ref": ref},
    )


@router.delete("/{agent_id}/credentials/{kind}/{ref}", status_code=204)
async def delete_agent_credential(
    agent_id: str,
    kind: str,
    ref: str,
    request: Request,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> None:
    """Remove one credential. The next forward falls back to the owner's."""
    _deny_non_human(user, request)
    repo = agent_credentials_repo()
    _load_agent(agent_id, user, conn, require_owner=True)
    if not repo.delete(agent_id, kind, ref):
        raise _err(404, "credential_not_found", "No such credential on this agent")
    log_safe(
        user_id=user["id"],
        action="agent.credential.delete",
        resource=f"agent:{agent_id}",
        params={"kind": kind, "ref": ref},
    )
