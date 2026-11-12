from __future__ import annotations

import logging
import os

import duckdb
from fastapi import APIRouter, Depends, Request
from jinja2 import TemplateError
from pydantic import BaseModel

from app.auth.dependencies import _get_db, get_optional_user

logger = logging.getLogger(__name__)

router = APIRouter(tags=["setup"])


class SetupInstall(BaseModel):
    server_url: str
    agnes_version: str | None
    cli_profile_name: str
    signed_in: bool
    script: str | None


def resolve_setup_script(conn: duckdb.DuckDBPyConnection, user: dict | None, server_url: str) -> str:
    from src.initial_workspace import resolve_prompt
    from src.prompt_render import make_prompt_env
    from src.welcome_template import _sanitize_banner_html, build_context, compute_default_agent_prompt

    override_content, _mode = resolve_prompt("install", conn)
    if not override_content:
        return compute_default_agent_prompt(conn, user=user, server_url=server_url)
    try:
        template = make_prompt_env().from_string(override_content)
        return _sanitize_banner_html(template.render(**build_context(user=user, server_url=server_url)))
    except (TemplateError, Exception) as exc:
        logger.warning("setup_page: override render failed (%s); falling back to default", exc)
        return compute_default_agent_prompt(conn, user=user, server_url=server_url)


@router.get("/api/setup/install", response_model=SetupInstall)
async def get_setup_install(
    request: Request,
    user: dict | None = Depends(get_optional_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> SetupInstall:
    """What the `/setup` page shows: this server's URL, version and CLI profile
    name for everyone, and the Claude Code setup script only for a signed-in
    caller."""
    from cli.profile import profile_name_from_server

    server_url = str(request.base_url).rstrip("/")
    version = os.environ.get("AGNES_VERSION", "dev")
    return SetupInstall(
        server_url=server_url,
        agnes_version=None if version == "dev" else version,
        cli_profile_name=profile_name_from_server(server_url) or "<name>",
        signed_in=user is not None,
        script=resolve_setup_script(conn, user, server_url) if user is not None else None,
    )
