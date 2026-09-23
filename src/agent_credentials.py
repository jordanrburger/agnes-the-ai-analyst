"""Agent credential vault — the vocabulary and the one tolerant read.

§A of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
Storage is ``src/repositories/agent_credentials_pg.py`` (Postgres-only); this
module holds what the forward seam, the policy gate and the management API
share so they cannot drift:

- the binding kinds and the git host aliases a credential may be bound to;
- the ``allowed_repos`` grammar for a git binding;
- :func:`agent_mcp_credential` — the read the MCP forward path uses, which
  treats "this instance runs the frozen DuckDB app-state backend" as "no
  agent credential" rather than an error (no agent credential can exist
  there, and the pre-existing credential chain must keep working).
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


def agent_mcp_credential(agent_id: str | None, source_id: str | None) -> str | None:
    """The agent's own credential for MCP source ``source_id``, or ``None``.

    ``None`` when either id is missing, when no binding exists, when the
    stored value fails its row binding, and on a DuckDB-backed instance
    (``RequiresPostgresBackend``). Any other read failure is logged and also
    reads as ``None`` — the caller then runs the pre-existing chain, exactly
    as it did before agents could hold credentials.
    """
    if not agent_id or not source_id:
        return None
    from src.repositories import RequiresPostgresBackend, agent_credentials_repo

    try:
        return agent_credentials_repo().get_secret(agent_id, BINDING_MCP_SOURCE, source_id)
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.warning(
            "agent credential lookup failed for agent %s / source %s — using the regular credential chain",
            agent_id,
            source_id,
            exc_info=True,
        )
        return None
