"""Agent credential vault — the vocabulary and the one tolerant read.

§A of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
Storage is ``src/repositories/agent_credentials_pg.py`` (Postgres-only); this
module holds what the forward seam, the policy gate and the management API
share so they cannot drift:

- the binding kinds and the git host aliases a credential may be bound to;
- the ``allowed_repos`` grammar for a git binding;
- :func:`agent_mcp_credential` — the read the MCP forward path uses, which
  treats "this instance runs the frozen DuckDB app-state backend" as "no
  agent credential" (none can exist there, and the pre-existing credential
  chain must keep working) but fails closed on a credential it cannot read;
- :func:`agent_git_hosts` / :func:`repo_allowed` — what the git broker (§D)
  and the ticket minters (the native manager) share, so
  "this agent may reach git" means one thing on every side.
"""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

BINDING_MCP_SOURCE = "mcp_source"
BINDING_GIT = "git"
BINDING_KINDS = (BINDING_MCP_SOURCE, BINDING_GIT)

#: Git hosts an agent credential may be bound to. New hosts are a code change,
#: never config — each one is an upstream the git broker (§D) will dial with
#: the credential attached.
GIT_CREDENTIAL_HOSTS = frozenset({"github.com"})

#: ``owner/repo`` or ``owner/*``. GitHub's own character set for owners and
#: repositories; nothing that could be read as a path traversal or a glob
#: beyond the single trailing ``*``.
_REPO_PATTERN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/(?:\*|[A-Za-z0-9._-]{1,100})$")

MAX_ALLOWED_REPOS = 100


def validate_allowed_repos(value: Any) -> list[str]:
    """Normalize ``config.allowed_repos`` for a git binding or raise ``ValueError``.

    Must be a non-empty list of ``owner/repo`` / ``owner/*`` strings. Order is
    preserved, duplicates dropped.
    """
    if not isinstance(value, list) or not value:
        raise ValueError("allowed_repos must be a non-empty list of 'owner/repo' or 'owner/*'")
    if len(value) > MAX_ALLOWED_REPOS:
        raise ValueError(f"allowed_repos may hold at most {MAX_ALLOWED_REPOS} entries")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _REPO_PATTERN_RE.match(item.strip()):
            raise ValueError(f"invalid allowed_repos entry {item!r}: expected 'owner/repo' or 'owner/*'")
        norm = item.strip()
        if norm.split("/", 1)[1] in (".", ".."):
            raise ValueError(f"invalid allowed_repos entry {item!r}")
        if norm not in out:
            out.append(norm)
    return out


GITHUB_APP_CONFIG_KEY = "github_app"

_GITHUB_APP_ID_RE = re.compile(r"^(?:[1-9][0-9]{0,11}|Iv[0-9A-Za-z._-]{1,40})$")
_INSTALLATION_ID_MAX = 10**15


def validate_github_app(value: Any, private_key: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"app_id", "installation_id"}:
        raise ValueError("github_app must be an object with exactly app_id and installation_id")
    app_id = value["app_id"]
    if isinstance(app_id, int) and not isinstance(app_id, bool):
        app_id = str(app_id)
    if not isinstance(app_id, str) or not _GITHUB_APP_ID_RE.match(app_id):
        raise ValueError("github_app.app_id must be the App's numeric ID or its client ID")
    installation_id = value["installation_id"]
    if isinstance(installation_id, str) and installation_id.isdigit():
        installation_id = int(installation_id)
    if (
        not isinstance(installation_id, int)
        or isinstance(installation_id, bool)
        or not 0 < installation_id < _INSTALLATION_ID_MAX
    ):
        raise ValueError("github_app.installation_id must be a positive integer")
    from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    try:
        key = load_pem_private_key(private_key.encode(), password=None)
    except (ValueError, TypeError) as exc:
        raise ValueError("the value must be the App's unencrypted PEM private key") from exc
    if isinstance(key, RSAPrivateKey):
        return {"app_id": app_id, "installation_id": installation_id}
    raise ValueError("the value must be the App's RSA private key")


class AgentCredentialUnavailable(Exception):
    """The agent holds — or may hold — its own credential for an MCP source,
    but it could not be read (undecryptable, bound to another row, or the
    lookup itself failed). Raised instead of returning ``None`` so the
    forward fails under the agent's identity rather than silently riding its
    owner's credential."""

    def __init__(self, agent_id: str, source_id: str) -> None:
        super().__init__(f"agent {agent_id}: its credential for MCP source {source_id} could not be read")
        self.agent_id = agent_id
        self.source_id = source_id


def agent_mcp_credential(agent_id: str | None, source_id: str | None) -> str | None:
    """The agent's own credential for MCP source ``source_id``, or ``None``
    when it holds none.

    ``None`` only when either id is missing, when the agent has no binding for
    the source, and on a DuckDB-backed instance (``RequiresPostgresBackend``,
    where none can exist) — the caller then runs the pre-existing chain.

    Fails closed otherwise: a binding that exists but cannot be read, and a
    lookup that errors (so whether one exists is unknown), raise
    :class:`AgentCredentialUnavailable`. Falling back would let an
    unattended agent act upstream as its owner (§A of the autonomous coding
    agents design).
    """
    if not agent_id or not source_id:
        return None
    from src.repositories import RequiresPostgresBackend, agent_credentials_repo

    try:
        repo = agent_credentials_repo()
        value = repo.get_secret(agent_id, BINDING_MCP_SOURCE, source_id)
        if value:
            return value
        if repo.get(agent_id, BINDING_MCP_SOURCE, source_id) is not None:
            raise AgentCredentialUnavailable(agent_id, source_id)
        return None
    except RequiresPostgresBackend:
        return None
    except AgentCredentialUnavailable:
        raise
    except Exception as exc:
        logger.warning(
            "agent credential lookup failed for agent %s / source %s — refusing the forward",
            agent_id,
            source_id,
            exc_info=True,
        )
        raise AgentCredentialUnavailable(agent_id, source_id) from exc


class McpSourceGone(LookupError):
    pass


class McpSourceChanged(RuntimeError):
    pass


def _missed_update(sources: Any, source_id: str) -> Exception:
    return McpSourceChanged(source_id) if sources.get(source_id) is not None else McpSourceGone(source_id)


def apply_mcp_source_update(fields: dict[str, Any], *, drop_credentials: bool, expected_updated_at: Any = None) -> int:
    from src.repositories import RequiresPostgresBackend, agent_credentials_repo, mcp_sources_repo

    sources = mcp_sources_repo()
    credentials = None
    if drop_credentials:
        try:
            credentials = agent_credentials_repo()
        except RequiresPostgresBackend:
            credentials = None
    if credentials is None:
        if not sources.update(**fields, expected_updated_at=expected_updated_at):
            raise _missed_update(sources, fields["id"])
        return 0
    with credentials.begin() as conn:
        if not sources.update(**fields, expected_updated_at=expected_updated_at, conn=conn):
            raise _missed_update(sources, fields["id"])
        return credentials.delete_for_binding(BINDING_MCP_SOURCE, fields["id"], conn=conn)


def drop_mcp_source_credentials(source_id: str) -> int:
    from src.repositories import RequiresPostgresBackend, agent_credentials_repo

    try:
        return agent_credentials_repo().delete_for_binding(BINDING_MCP_SOURCE, source_id)
    except RequiresPostgresBackend:
        return 0


def agent_git_hosts(agent_id: str | None) -> list[str]:
    """Git host aliases the agent holds a credential for, sorted.

    Tolerant, unlike :func:`agent_mcp_credential`: an empty list on a DuckDB
    app-state instance and (logged) on any read failure. Callers use it to
    decide whether to mint a ``git`` broker ticket at all — "no git" is the
    safe answer when the vault cannot be read; the broker route itself reads
    the credential again, strictly, on every request.
    """
    if not agent_id:
        return []
    from src.repositories import RequiresPostgresBackend, agent_credentials_repo

    try:
        rows = agent_credentials_repo().list_for_agent(agent_id)
    except RequiresPostgresBackend:
        return []
    except Exception:
        logger.warning("agent git credential listing failed for agent %s — treating as none", agent_id, exc_info=True)
        return []
    return sorted(
        {str(r.get("ref")) for r in rows if r.get("kind") == BINDING_GIT and r.get("ref") in GIT_CREDENTIAL_HOSTS}
    )


def agent_has_git_credential(agent_id: object) -> bool:
    """Whether a sandbox running ``agent_id`` gets the git broker at all.

    The one condition every side keys off (§D): the native manager's ``git``
    ticket and ``AGNES_GIT_BROKER`` env. A non-string id — no agent,
    or a test double's attribute — is simply "no".
    """
    if not isinstance(agent_id, str) or not agent_id:
        return False
    return bool(agent_git_hosts(agent_id))


def repo_allowed(allowed_repos: Any, owner: str, repo: str) -> bool:
    """Whether ``owner/repo`` matches one entry of a binding's ``allowed_repos``.

    The grammar (``_REPO_PATTERN_RE``) admits exactly two shapes — a literal
    ``owner/repo`` and a whole-owner ``owner/*`` — so matching is those two
    comparisons, case-insensitive like GitHub's own names. This is the
    spec's fnmatch semantics restricted to its only legal pattern, without
    handing fnmatch a string whose ``[``/``?`` could widen it.
    """
    if not isinstance(allowed_repos, list) or not owner or not repo:
        return False
    want_owner, want_repo = owner.lower(), repo.lower()
    for entry in allowed_repos:
        if not isinstance(entry, str) or "/" not in entry:
            continue
        p_owner, p_repo = entry.strip().lower().split("/", 1)
        if p_owner != want_owner:
            continue
        if p_repo == "*" or p_repo == want_repo:
            return True
    return False
