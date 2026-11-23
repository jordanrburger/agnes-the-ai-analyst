from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.auth._common import safe_next_path
from app.auth.login_options import email_offered, login_buttons, login_error_message
from app.instance_config import (
    get_allowed_domains,
    get_instance_brand,
    get_instance_copyright,
    get_instance_logo_svg,
    get_instance_name,
    instance_name_is_generic,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginProvider(BaseModel):
    name: str
    label: str
    url: str
    variant: Literal["primary", "secondary"]


class LoginOptions(BaseModel):
    instance_name: str
    operator: str
    logo_svg: str
    providers: list[LoginProvider]
    error: str | None
    next: str
    google_url: str | None
    allowed_domains: list[str]


def provider_url(providers: list[LoginProvider], name: str) -> str | None:
    urls = [provider.url for provider in providers if provider.name == name]
    return urls[0] if urls else None


@router.get("/login-options", response_model=LoginOptions)
def login_options(
    next: str = Query(default=""),
    error: str = Query(default=""),
) -> LoginOptions:
    """What the signed-out sign-in pages show: the offered providers, the
    instance branding and the message for an OAuth callback error. Public and
    free of anything sensitive; `next` is kept only when it is a same-site path."""
    from app.web.route_helpers import svg_scope

    next_path = safe_next_path(next, default="") if len(next) <= 2048 else ""
    providers = [LoginProvider(**button) for button in login_buttons(next_path)]
    return LoginOptions(
        instance_name="" if instance_name_is_generic() else get_instance_name(),
        operator=get_instance_copyright() or "",
        logo_svg=str(svg_scope(get_instance_logo_svg(), "login")),
        providers=providers,
        error=login_error_message(error, get_instance_brand()) if error else None,
        next=next_path,
        google_url=provider_url(providers, "google"),
        allowed_domains=list(get_allowed_domains()) if email_offered() else [],
    )
