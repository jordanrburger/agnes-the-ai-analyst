from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.computers import _caller, owned_computer, require_computer_browser_enabled, require_computers_enabled
from app.auth.human_witnessed import deny_non_human
from src.computers import login_store
from src.computers.config import screens_enabled
from src.computers.errors import ComputerError

router = APIRouter(tags=["computers"])


def require_computer_screens_enabled() -> None:
    if not screens_enabled():
        raise HTTPException(status_code=404, detail="computer_screens_disabled")


_OWNER_GATES = [
    Depends(require_computers_enabled),
    Depends(require_computer_browser_enabled),
    Depends(require_computer_screens_enabled),
]
_EXTENSION_GATES = [Depends(require_computer_screens_enabled)]


@contextmanager
def _mapped() -> Iterator[None]:
    try:
        yield
    except ComputerError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


class LoginStoreSiteOut(BaseModel):
    origin: str = Field(description="The site, as an https origin.")
    cookies: int = Field(description="How many cookies are held for the site; never their values.")
    local_items: int = Field(description="How many local storage items are held for the site; never their values.")
    captured_at: str | None = None


class LoginStoreOut(BaseModel):
    sites: list[LoginStoreSiteOut]
    captured_at: str | None = None


class CookieIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(max_length=login_store.MAX_NAME_CHARS)
    value: str = Field(max_length=login_store.MAX_COOKIE_VALUE_CHARS, repr=False)
    domain: str | None = Field(default=None, max_length=253)
    path: str | None = Field(default=None, max_length=512)
    secure: bool = False
    httpOnly: bool = False
    hostOnly: bool = False
    sameSite: str | None = Field(default=None, max_length=32)
    expirationDate: float | None = None


class SiteIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    origin: str = Field(max_length=300)
    cookies: list[CookieIn] = Field(default_factory=list, max_length=login_store.MAX_COOKIES_PER_SITE)
    local: dict[str, str] = Field(default_factory=dict, max_length=login_store.MAX_LOCAL_PER_SITE, repr=False)


class LoginStoreCaptureBody(BaseModel):
    nonce: str = Field(default="", max_length=64)
    sites: list[SiteIn] = Field(default_factory=list, max_length=100)


class LoginStoreCaptureOut(BaseModel):
    sites: int
    dropped: int = Field(description="Sites left out because the store is capped at 512 KB.")


class ExtensionCommandOut(BaseModel):
    capture: bool
    nonce: str | None = None


class ExtensionValuesOut(BaseModel):
    unchanged: bool
    captured_at: str
    sites: list[dict[str, Any]] = Field(repr=False)


@router.get(
    "/api/v1/computers/{computer_id}/login-store",
    response_model=LoginStoreOut,
    dependencies=_OWNER_GATES,
)
def get_login_store(computer_id: str, user: dict = Depends(_caller)) -> dict:
    """List the sites in a computer's login store, with how many cookies and local storage items each holds and when it was captured, never a value. The store holds the cookies and local storage of the sites the owner signed in to on the computer's own screen, captured when the owner hands the computer back; each agent's browser starts with them. Only the computer's owner."""
    with _mapped():
        return login_store.list_sites(owned_computer(computer_id, user)["id"])


@router.delete(
    "/api/v1/computers/{computer_id}/login-store",
    status_code=204,
    dependencies=_OWNER_GATES,
)
def clear_login_store(computer_id: str, request: Request, user: dict = Depends(_caller)) -> Response:
    """Clear a computer's login store: the captured cookies and local storage are deleted from the vault. Browsers that already started keep what they were given until they close. Only the computer's owner, signed in as a person. Audited as `computer.login_store_clear`."""
    deny_non_human(user, request, what="Clearing a computer's login store")
    with _mapped():
        login_store.clear(owned_computer(computer_id, user)["id"])
    return Response(status_code=204)


@router.get(
    "/api/v1/computers/{computer_id}/login-store/extension/poll",
    response_model=ExtensionCommandOut,
    dependencies=_EXTENSION_GATES,
)
async def extension_poll(
    computer_id: str,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
    profile: str = Header(default="", alias="X-Agnes-Profile", max_length=64, pattern="^[A-Za-z0-9_-]*$"),
) -> dict:
    """Wait up to 20 seconds for a request to capture the sites the owner signed in to, and answer it or answer `capture: false`. A request answers only the browser it targets: the owner's browser (no `X-Agnes-Profile`) or the agent profile that was held. Called only by the helper in the owner's browser or in an agent's profile, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); no person or agent calls it. `403 extension_token_invalid`."""
    with _mapped():
        return await login_store.next_command(computer_id, token, profile)


@router.post(
    "/api/v1/computers/{computer_id}/login-store/capture",
    response_model=LoginStoreCaptureOut,
    dependencies=_EXTENSION_GATES,
)
def capture_login_store(
    computer_id: str,
    body: LoginStoreCaptureBody,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
    profile: str = Header(default="", alias="X-Agnes-Profile", max_length=64, pattern="^[A-Za-z0-9_-]*$"),
) -> dict:
    """Store the cookies and local storage of the sites the owner signed in to, sent by the helper in the owner's browser right after the owner handed the computer back. Called only by that helper, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); no person or agent calls it. Sites outside the computer's allowed sites are dropped; the store is capped at 512 KB and the largest sites are left out first. `403 extension_token_invalid`, `409 capture_not_requested` when no hand back asked for it or `nonce` is not the latest request's (a newer hand back replaced it). Audited as `computer.login_store_capture`, counts only."""
    with _mapped():
        return login_store.capture(computer_id, token, [site.model_dump() for site in body.sites], body.nonce, profile)


@router.get(
    "/api/v1/computers/{computer_id}/login-store/extension/values",
    response_model=ExtensionValuesOut,
    dependencies=_EXTENSION_GATES,
)
def extension_values(
    computer_id: str,
    since: str = "",
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
) -> dict:
    """Give the helper in an agent's browser profile the login store to set before its first page: cookies and local storage of the sites the computer's allowed sites cover. `since` is the capture time the helper already applied; the answer is `unchanged: true` without values when the store has not changed. Called only by that helper, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); no person or agent calls it, and the values never reach a tool result or a transcript. `403 extension_token_invalid`. Audited as `computer.login_store_inject`, counts only."""
    with _mapped():
        return login_store.values(computer_id, token, since)
