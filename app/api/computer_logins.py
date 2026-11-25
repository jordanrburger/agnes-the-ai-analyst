from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.agent_topics import require_posting_session
from app.api.computers import (
    _caller,
    _reader,
    owned_computer,
    require_computer_browser_enabled,
    require_computers_enabled,
)
from app.auth.human_witnessed import deny_non_human
from src.computers import logins, screens
from src.computers import service as computers_service
from src.computers.config import logins_enabled, screens_enabled
from src.computers.errors import ComputerError

router = APIRouter(tags=["computers"])


def require_computer_logins_enabled() -> None:
    if not logins_enabled():
        raise HTTPException(status_code=404, detail="computer_logins_disabled")


_OWNER_GATES = [
    Depends(require_computers_enabled),
    Depends(require_computer_browser_enabled),
    Depends(require_computer_logins_enabled),
]
_EXTENSION_GATES = [Depends(require_computer_logins_enabled)]


@contextmanager
def _mapped() -> Iterator[None]:
    try:
        yield
    except ComputerError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


class LoginOut(BaseModel):
    id: str
    computer_id: str
    origin: str = Field(description="The site the login is for, as an https origin.")
    label: str
    username: str
    created_by: str | None = None
    created_at: str
    last_used_at: str | None = None


class LoginCreate(BaseModel):
    origin: str = Field(min_length=1, max_length=300)
    label: str = Field(default="", max_length=120)
    username: str = Field(min_length=1, max_length=logins.MAX_USERNAME_CHARS)
    password: str = Field(min_length=logins.MIN_SCRUBBED_CHARS, max_length=logins.MAX_PASSWORD_CHARS, repr=False)


class LoginsCheckOut(BaseModel):
    connected: bool = Field(description="The filler in the computer's browser asked Agnes for work in the last minute.")
    seen_seconds_ago: int | None = None
    logins: int


class FillBody(BaseModel):
    site: str = Field(default="", max_length=300)
    login_id: str = Field(default="", max_length=64)


class FillOut(BaseModel):
    filled: bool
    login_id: str
    origin: str
    fields: list[str]


class ExtensionRequestOut(BaseModel):
    grant: str | None = None
    nonce: str | None = None
    origin: str | None = None


class RedeemBody(BaseModel):
    grant: str = Field(min_length=1, max_length=8192)
    page_origin: str = Field(min_length=1, max_length=300)


class RedeemOut(BaseModel):
    nonce: str
    origin: str
    username: str
    password: str = Field(repr=False)


class ResultBody(BaseModel):
    nonce: str = Field(min_length=1, max_length=64)
    filled: list[str] = Field(default_factory=list, max_length=8)
    error: str | None = Field(default=None, max_length=64)


@router.get(
    "/api/v1/computers/{computer_id}/logins/check",
    response_model=LoginsCheckOut,
    dependencies=_OWNER_GATES,
)
def check_logins(computer_id: str, user: dict = Depends(_reader)) -> dict:
    """Say whether the filler in the computer's browser answers: `connected` is true when it asked Agnes for work within the last minute, which it does while the computer's browser is open in a conversation. The first-time setup check for an owner; the count of saved logins rides along. Only the computer's owner."""
    with _mapped():
        return logins.extension_status(owned_computer(computer_id, user))


@router.get(
    "/api/v1/computers/{computer_id}/logins",
    response_model=list[LoginOut],
    dependencies=_OWNER_GATES,
)
def list_logins(computer_id: str, user: dict = Depends(_reader)) -> list[dict]:
    """List the logins saved for a computer's browser: the site, label and username of each, never a password. Only the computer's owner."""
    with _mapped():
        return logins.list_logins(owned_computer(computer_id, user))


@router.post(
    "/api/v1/computers/{computer_id}/logins",
    response_model=LoginOut,
    status_code=201,
    dependencies=_OWNER_GATES,
)
def add_login(computer_id: str, body: LoginCreate, request: Request, user: dict = Depends(_caller)) -> dict:
    """Save a login for a site on a computer: `origin` is an https site such as `example.com` (stored as `https://example.com`), `username` and `password` the sign-in. The password goes to the vault and is never returned or shown again; the computer's agents ask for it to be typed into a page with the fill tool and never see it. `409 login_exists` for the same username on the same site, `409 too_many_logins` past 50, `422 invalid_origin` for a value that is not an https site. Only the computer's owner, signed in as a person. Audited as `computer.login_add`."""
    deny_non_human(user, request, what="Saving a login on a computer")
    with _mapped():
        return logins.add_login(
            owned_computer(computer_id, user), user["id"], body.origin, body.label, body.username, body.password
        )


@router.delete(
    "/api/v1/computers/{computer_id}/logins/{login_id}",
    status_code=204,
    dependencies=_OWNER_GATES,
)
def remove_login(computer_id: str, login_id: str, request: Request, user: dict = Depends(_caller)) -> Response:
    """Remove a saved login and its password from the vault. `404 login_not_found` when the computer has no such login. Only the computer's owner, signed in as a person. Audited as `computer.login_remove`."""
    deny_non_human(user, request, what="Removing a saved login")
    with _mapped():
        logins.remove_login(owned_computer(computer_id, user), login_id)
    return Response(status_code=204)


@router.post(
    "/api/v1/computers/{computer_id}/logins/fill",
    response_model=FillOut,
    dependencies=_OWNER_GATES,
)
async def fill_login(
    computer_id: str, body: FillBody, principal: tuple[str, str, str] = Depends(require_posting_session)
) -> dict:
    """Have the computer's browser type a saved login into the page it shows, without the password passing through the caller. Give the `site` (`example.com`) or a `login_id` from the list; the browser must already be on that site's sign-in page. The filler in the browser asks Agnes for the login for this one fill, Agnes releases it only when the page's origin is the login's site and the computer's allowed sites cover it, and the answer names the site and the fields filled, never a value. `404 login_not_found`, `403 not_this_sessions_computer` from a conversation that runs in another computer, `409 login_ambiguous|origin_mismatch|site_not_allowed|tab_mismatch|no_login_fields|form_posts_elsewhere|extension_not_connected|computer_not_running|fill_in_progress`, `504 fill_timed_out`. Only from a conversation that runs in this computer, of the computer's owner, or from the agent's own credential acting for them. Audited as `computer.login_fill`; every release and refusal of the password is also recorded as `computer.login_use`."""
    session_id, user_id, _email = principal
    with _mapped():
        computer = owned_computer(computer_id, {"id": user_id})
        if await asyncio.to_thread(computers_service.session_computer_id, session_id, user_id) != computer["id"]:
            raise ComputerError(
                403, "not_this_sessions_computer", "A conversation fills logins only on its own computer."
            )
        profile = ""
        if screens_enabled():
            profile = await asyncio.to_thread(screens.profile_for_session, session_id)
        return await logins.fill(computer, user_id, session_id, body.site, body.login_id, profile)


@router.get(
    "/api/v1/computers/{computer_id}/logins/extension/poll",
    response_model=ExtensionRequestOut,
    dependencies=_EXTENSION_GATES,
)
async def extension_poll(
    computer_id: str,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
    profile: str = Header(default="", alias="X-Agnes-Profile", max_length=64, pattern="^[A-Za-z0-9_-]*$"),
) -> dict:
    """Wait up to 20 seconds for a fill request for this computer and answer it, or answer empty. Called only by the filler inside the computer's browser, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); no person or agent calls it. `403 extension_token_invalid`."""
    with _mapped():
        return await logins.next_request(computer_id, token, profile)


@router.post(
    "/api/v1/computers/{computer_id}/logins/extension/redeem",
    response_model=RedeemOut,
    dependencies=_EXTENSION_GATES,
)
def extension_redeem(
    computer_id: str,
    body: RedeemBody,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
) -> dict:
    """Release a saved login to the filler inside the computer's browser, for one fill Agnes asked for. Called only by the filler, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); no person or agent calls it. The body carries the signed, single-use fill grant and the origin of the tab the filler sees; the values are answered only when the grant is valid and unexpired, the tab's origin is the login's site and the computer's allowed sites cover it. `403 extension_token_invalid|invalid_grant`, `404 login_not_found|credential_missing`, `409 origin_mismatch|site_not_allowed|grant_used|grant_expired`. Every release and refusal is recorded as `computer.login_use`."""
    with _mapped():
        return logins.redeem(computer_id, token, body.grant, body.page_origin)


@router.post(
    "/api/v1/computers/{computer_id}/logins/extension/result",
    status_code=204,
    dependencies=_EXTENSION_GATES,
)
def extension_result(
    computer_id: str,
    body: ResultBody,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
) -> Response:
    """Tell Agnes how a fill ended: the field kinds typed and, when it failed, an error code. Called only by the filler inside the computer's browser, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); the answer never carries a value. `403 extension_token_invalid`."""
    with _mapped():
        logins.report(computer_id, token, body.nonce, body.filled, body.error)
    return Response(status_code=204)
