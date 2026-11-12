from __future__ import annotations

from typing import Literal

import duckdb
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from app.auth.dependencies import _get_db, get_current_user

router = APIRouter(tags=["home"])


class HomeAgent(BaseModel):
    id: str
    label: str
    capability: Literal["commands", "connector"]
    hint: str
    icon_url: str | None
    connect_guide: bool


class HomePage(BaseModel):
    onboarded: bool
    is_admin: bool
    workspace_dir: str
    workspace_launcher_word: str
    automode: bool
    status_frame: bool
    overview_html: str
    news_intro_html: str
    agents: list[HomeAgent]
    example_prompts: list[str]
    setup_script: str
    mcp_connector_ui: bool
    cli_profile_name: str
    macos_app_download: bool
    macos_app_connect_url: str | None


def _news_intro_html() -> str:
    from app.instance_config import get_news_enabled
    from src.repositories import news_template_repo

    if not get_news_enabled():
        return ""
    news = news_template_repo().get_current_published()
    return (news or {}).get("intro") or ""


@router.get("/api/home", response_model=HomePage)
def get_home(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> HomePage:
    """What the `/home` page shows the caller: whether they finished setup,
    the agents the setup prompt can target, example prompts built from the
    data they can query, the setup script for Claude Code, and the operator's
    overview and news intro as sanitized HTML, and what the connect and CLI
    setup needs: whether the MCP connector is offered, the CLI profile name
    for a second instance, and whether the macOS app is offered with its
    sign-in link."""
    from app.api.desktop_artifacts import download_enabled
    from app.auth.access import is_user_admin
    from app.instance_config import (
        get_home_automode_visibility,
        get_home_status_frame_visibility,
        get_instance_brand_short,
        get_instance_overview,
        get_mcp_connector_ui_enabled,
        get_workspace_dir_name,
        get_workspace_launcher_word,
    )
    from app.web.agent_registry import build_example_prompts, visible_agents
    from app.web.route_helpers import macos_app_connect_url
    from app.web.static_assets import static_url
    from cli.profile import profile_name_from_server
    from src.repositories import users_repo
    from src.sanitize_news import sanitize
    from src.welcome_template import render_agent_prompt_banner

    urow = users_repo().get_by_id(user["id"])
    server_url = str(request.base_url).rstrip("/")
    return HomePage(
        onboarded=bool(urow.get("onboarded")) if urow else False,
        is_admin=is_user_admin(user["id"], conn),
        workspace_dir=get_workspace_dir_name(),
        workspace_launcher_word=get_workspace_launcher_word(),
        automode=get_home_automode_visibility(),
        status_frame=get_home_status_frame_visibility(),
        overview_html=sanitize(get_instance_overview()),
        news_intro_html=sanitize(_news_intro_html()),
        agents=[
            HomeAgent(
                id=agent.id,
                label=agent.label,
                capability=agent.capability,
                hint=agent.hint,
                icon_url=static_url(agent.icon) if agent.icon else None,
                connect_guide=agent.connect_guide,
            )
            for agent in visible_agents()
        ],
        example_prompts=build_example_prompts(conn, user, get_instance_brand_short()),
        setup_script=render_agent_prompt_banner(conn, user=user, server_url=server_url),
        mcp_connector_ui=get_mcp_connector_ui_enabled(),
        cli_profile_name=profile_name_from_server(server_url) or "<name>",
        macos_app_download=download_enabled(),
        macos_app_connect_url=macos_app_connect_url(request),
    )
