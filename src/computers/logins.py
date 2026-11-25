from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from src.computers.errors import ComputerError

logger = logging.getLogger(__name__)

VAULT_PREFIX = "computer_login/"
TOKEN_PREFIX = "computer_logins/extension_token/"
STORE_PREFIX = "computer_login_store/"
GRANT_VERSION = 1
GRANT_TTL_SECONDS = 60
POLL_WAIT_SECONDS = 20.0
FILL_WAIT_SECONDS = 30.0
SEEN_TTL_SECONDS = 90
CONNECTED_SECONDS = 60
TICK_SECONDS = 0.5
MAX_LOGINS = 50
MAX_USERNAME_CHARS = 512
MAX_PASSWORD_CHARS = 1024
MIN_SCRUBBED_CHARS = 4
REDACTED = "[hidden: a saved login]"
UNCHECKED = "[hidden: the saved logins could not be checked]"
FRAME_KEYS = frozenset({"type", "id", "tool_use_id", "name", "seq", "request_id", "session_id", "is_error"})
USED_ACTION = "computer.login_use"
HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
EXTENSION_REFUSALS = {
    "origin_mismatch": (409, "The browser is not on the page the login was saved for; open that site first."),
    "site_not_allowed": (409, "The computer's allowed sites do not cover that page."),
    "tab_mismatch": (409, "The browser shows that page in more than one tab, or it changed during the fill."),
    "no_login_fields": (409, "The page has no sign-in fields the filler could find."),
    "form_posts_elsewhere": (409, "The sign-in form posts to a different site than the login was saved for."),
    "not_a_password_field": (409, "The password field of the page is not a password input."),
    "grant_used": (409, "The fill request was already used or has expired; ask again."),
    "grant_expired": (409, "The fill request expired; ask again."),
    "credential_missing": (404, "The saved login's password is no longer in the vault; remove it and save it again."),
    "login_not_found": (404, "That saved login no longer exists."),
}


def normalize_origin(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ComputerError(422, "invalid_origin", "A site is required, such as https://www.example.com.")
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise ComputerError(422, "invalid_origin", "That is not a valid https address.") from None
    if parts.scheme.lower() != "https":
        raise ComputerError(422, "invalid_origin", "Only an https site can hold a saved login.")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ComputerError(422, "invalid_origin", "Give the site only: https, the host and an optional port.")
    host = (parts.hostname or "").rstrip(".")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ComputerError(422, "invalid_origin", "That is not a valid domain name.") from None
    if not HOST_RE.match(host) or ".." in host:
        raise ComputerError(422, "invalid_origin", "That is not a valid domain name.")
    return f"https://{host}" if port in (None, 443) else f"https://{host}:{port}"


def _comparable(value: str) -> str | None:
    try:
        return normalize_origin(value)
    except ComputerError:
        return None


def allowed_by_sites(computer: dict, origin: str | None) -> bool:
    sites = [str(site) for site in computer.get("allowed_origins") or [] if str(site).strip()]
    if not sites:
        return True
    page = _comparable(origin or "")
    return page is not None and page in {_comparable(site) for site in sites}


def _logins() -> Any:
    from src.repositories import computer_logins_repo

    return computer_logins_repo()


def _vault() -> Any:
    from src.repositories import system_secrets_repo

    return system_secrets_repo()


def _coordination() -> Any:
    from app.coordination import coordination

    return coordination()


def public(row: dict) -> dict:
    return {
        key: row[key]
        for key in ("id", "computer_id", "origin", "label", "username", "created_by", "created_at", "last_used_at")
    }


def list_logins(computer: dict) -> list[dict]:
    return [public(row) for row in _logins().list_for_computer(computer["id"])]


def _envelope(computer_id: str, origin: str, username: str, password: str) -> str:
    return json.dumps({"c": computer_id, "o": origin, "u": username, "p": password}, separators=(",", ":"))


def add_login(computer: dict, created_by: str, origin: str, label: str, username: str, password: str) -> dict:
    origin = normalize_origin(origin)
    username = username.strip()
    if not username or len(username) > MAX_USERNAME_CHARS:
        raise ComputerError(422, "invalid_username", f"The username is 1 to {MAX_USERNAME_CHARS} characters.")
    if len(password) < MIN_SCRUBBED_CHARS or len(password) > MAX_PASSWORD_CHARS:
        raise ComputerError(
            422, "invalid_password", f"The password is {MIN_SCRUBBED_CHARS} to {MAX_PASSWORD_CHARS} characters."
        )
    existing = _logins().list_for_computer(computer["id"])
    if len(existing) >= MAX_LOGINS:
        raise ComputerError(409, "too_many_logins", f"A computer holds at most {MAX_LOGINS} saved logins.")
    if any(row["origin"] == origin and row["username"] == username for row in existing):
        raise ComputerError(409, "login_exists", "That username is already saved for that site.")
    repo = _logins()
    with repo.begin() as conn:
        row = repo.create(computer["id"], origin, label.strip(), username, created_by, conn=conn)
        _vault().upsert(row["secret_ref"], _envelope(computer["id"], origin, username, password), conn=conn)
    return public(row)


def remove_login(computer: dict, login_id: str) -> dict:
    row = _logins().get(login_id)
    if row is None or row["computer_id"] != computer["id"]:
        raise ComputerError(404, "login_not_found", "No such saved login on this computer.")
    repo = _logins()
    with repo.begin() as conn:
        _vault().delete(row["secret_ref"], conn=conn)
        repo.delete(login_id, conn=conn)
    return public(row)


def forget_computer(computer_id: str, then: Callable[[], None]) -> None:
    from src.repository_errors import RequiresPostgresBackend

    try:
        repo = _logins()
    except RequiresPostgresBackend:
        then()
        return
    vault = _vault()
    with repo.begin() as conn:
        for row in repo.list_for_computer(computer_id):
            vault.delete(row["secret_ref"], conn=conn)
            repo.delete(row["id"], conn=conn)
        vault.delete(TOKEN_PREFIX + computer_id, conn=conn)
        vault.delete(STORE_PREFIX + computer_id, conn=conn)
        then()


def _password(row: dict) -> str | None:
    raw = _vault().get(row["secret_ref"])
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if (
        not isinstance(data, dict)
        or data.get("c") != row["computer_id"]
        or data.get("o") != row["origin"]
        or data.get("u") != row["username"]
        or not isinstance(data.get("p"), str)
        or not data["p"]
    ):
        logger.error("computer login %s: the vault entry does not belong to its row", row["id"])
        return None
    return data["p"]


def extension_token(computer_id: str) -> str:
    vault = _vault()
    name = TOKEN_PREFIX + computer_id
    token = vault.get(name)
    if not token:
        vault.insert_if_absent(name, secrets.token_urlsafe(32))
        token = vault.get(name)
    if not token:
        raise ComputerError(503, "computer_credentials_unavailable", "The computer's login credential is unavailable.")
    return token


def extension_env(computer: dict) -> dict[str, str]:
    from src.computers.config import logins_enabled, screens_enabled, teach_enabled

    logins_on, teach_on = logins_enabled(), teach_enabled()
    if not (logins_on or teach_on or screens_enabled()):
        return {}
    try:
        token = extension_token(computer["id"])
    except Exception:
        logger.warning("computer logins: no extension credential for %s", computer.get("id"), exc_info=True)
        return {}
    env = {"AGNES_COMPUTER_ID": str(computer["id"]), "AGNES_COMPUTER_LOGIN_TOKEN": token}
    if logins_on:
        env["AGNES_COMPUTER_LOGINS"] = "1"
    if teach_on:
        env["AGNES_COMPUTER_TEACH"] = "1"
    return env


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(token: str, body: str) -> str:
    return _b64(hmac.new(token.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest())


def sign_grant(token: str, payload: dict[str, Any]) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{body}.{_signature(token, body)}"


def _open_grant(token: str, grant: str) -> dict[str, Any]:
    body, _, signature = str(grant or "").partition(".")
    if not body or not signature or not hmac.compare_digest(signature, _signature(token, body)):
        raise ComputerError(403, "invalid_grant", "The fill grant is not signed by this computer's credential.")
    try:
        payload = json.loads(_unb64(body))
    except ValueError:
        raise ComputerError(403, "invalid_grant", "The fill grant is not readable.") from None
    if not isinstance(payload, dict) or payload.get("v") != GRANT_VERSION:
        raise ComputerError(403, "invalid_grant", "The fill grant is not readable.")
    return payload


def check_token(computer_id: str, token: str) -> str:
    expected = _vault().get(TOKEN_PREFIX + computer_id) if computer_id else None
    if not expected or not token or not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise ComputerError(403, "extension_token_invalid", "That is not the credential of this computer's filler.")
    return expected


def _key(kind: str, name: str) -> str:
    return f"computer_logins/{kind}/{name}"


def _mark_seen(computer_id: str) -> None:
    _coordination().kv_set(_key("seen", computer_id), str(time.time()), ttl_s=SEEN_TTL_SECONDS)


def extension_status(computer: dict) -> dict:
    raw = _coordination().kv_get(_key("seen", computer["id"]))
    try:
        age = max(0, int(time.time() - float(raw))) if raw else None
    except ValueError:
        age = None
    return {
        "connected": age is not None and age <= CONNECTED_SECONDS,
        "seen_seconds_ago": age,
        "logins": len(_logins().list_for_computer(computer["id"])),
    }


def _pending_key(computer_id: str, profile: str) -> str:
    return _key("pending", f"{computer_id}/{profile}" if profile else computer_id)


async def next_request(computer_id: str, token: str, profile: str = "") -> dict:
    check_token(computer_id, token)
    deadline = time.monotonic() + POLL_WAIT_SECONDS
    while True:
        _mark_seen(computer_id)
        raw = _coordination().kv_get(_pending_key(computer_id, profile))
        if raw:
            try:
                pending = json.loads(raw)
            except ValueError:
                pending = None
            if isinstance(pending, dict):
                return {"grant": pending.get("grant"), "nonce": pending.get("nonce"), "origin": pending.get("origin")}
        if time.monotonic() >= deadline:
            return {"grant": None, "nonce": None, "origin": None}
        await asyncio.sleep(TICK_SECONDS)


def _set_result(nonce: str, result: dict) -> None:
    _coordination().kv_set(_key("result", nonce), json.dumps(result), ttl_s=GRANT_TTL_SECONDS)


def _audit_use(payload: dict, page_origin: str | None, outcome: str, result: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=payload.get("caller_user_id") or None,
        action=USED_ACTION,
        resource=f"computer:{payload.get('computer_id')}",
        result=result,
        params={
            "computer_id": payload.get("computer_id"),
            "login_id": payload.get("login_id"),
            "origin": payload.get("origin"),
            "page_origin": page_origin,
            "session_id": payload.get("session_id"),
            "outcome": outcome,
        },
    )


def redeem(computer_id: str, token: str, grant: str, page_origin: str) -> dict:
    expected = check_token(computer_id, token)
    payload = _open_grant(expected, grant)
    nonce = str(payload.get("nonce") or "")
    if payload.get("computer_id") != computer_id or not nonce:
        raise ComputerError(403, "invalid_grant", "The fill grant is for another computer.")
    page = _comparable(page_origin) or ""

    def refuse(code: str) -> ComputerError:
        status, message = EXTENSION_REFUSALS[code]
        _set_result(nonce, {"error": code})
        _coordination().kv_delete(_key("pending", computer_id))
        _audit_use(payload, page or None, code, "denied")
        return ComputerError(status, code, message)

    if not isinstance(payload.get("exp"), int) or payload["exp"] < int(time.time()):
        raise refuse("grant_expired")
    if _coordination().kv_delete(_key("grant", nonce)) is None:
        raise refuse("grant_used")
    row = _logins().get(str(payload.get("login_id") or ""))
    if row is None or row["computer_id"] != computer_id or row["origin"] != payload.get("origin"):
        raise refuse("login_not_found")
    if page != row["origin"]:
        raise refuse("origin_mismatch")
    from src.repositories import computers_repo

    computer = computers_repo().get(computer_id) or {}
    if not allowed_by_sites(computer, row["origin"]) or not allowed_by_sites(computer, page):
        raise refuse("site_not_allowed")
    password = _password(row)
    if password is None:
        raise refuse("credential_missing")
    _coordination().kv_delete(_key("pending", computer_id))
    _logins().touch_used(row["id"])
    _audit_use(payload, page, "released", "success")
    return {"nonce": nonce, "origin": row["origin"], "username": row["username"], "password": password}


def report(computer_id: str, token: str, nonce: str, filled: list[str], error: str | None) -> None:
    check_token(computer_id, token)
    if not nonce or len(nonce) > 64:
        raise ComputerError(422, "invalid_nonce", "That is not a fill request.")
    _set_result(nonce, {"error": error[:64] if error else None, "filled": [str(label)[:16] for label in filled[:8]]})
    _coordination().kv_delete(_key("pending", computer_id))


async def fill(
    computer: dict, caller_user_id: str, session_id: str | None, site: str, login_id: str, profile: str = ""
) -> dict:
    row = await asyncio.to_thread(_choose, computer, site, login_id)
    if computer.get("status") != "running":
        raise ComputerError(409, "computer_not_running", "The computer is not running.")
    if not allowed_by_sites(computer, row["origin"]):
        raise ComputerError(409, "site_not_allowed", "The computer's allowed sites do not include that site.")
    coordination = _coordination()
    if coordination.kv_get(_key("seen", computer["id"])) is None:
        raise ComputerError(
            409,
            "extension_not_connected",
            "The computer's browser has no filler connected; its owner checks it with `agnes computer logins check`.",
        )
    token = await asyncio.to_thread(extension_token, computer["id"])
    nonce = secrets.token_hex(16)
    lease = _key("lease", computer["id"])
    if not coordination.lease_acquire(lease, nonce, ttl_s=GRANT_TTL_SECONDS):
        raise ComputerError(409, "fill_in_progress", "Another fill is running on this computer; wait a moment.")
    payload = {
        "v": GRANT_VERSION,
        "computer_id": computer["id"],
        "login_id": row["id"],
        "origin": row["origin"],
        "nonce": nonce,
        "caller_user_id": caller_user_id,
        "session_id": session_id,
        "exp": int(time.time()) + GRANT_TTL_SECONDS,
    }
    grant = sign_grant(token, payload)
    try:
        coordination.kv_set(_key("grant", nonce), "1", ttl_s=GRANT_TTL_SECONDS)
        coordination.kv_set(
            _pending_key(computer["id"], profile),
            json.dumps({"grant": grant, "nonce": nonce, "origin": row["origin"]}),
            ttl_s=GRANT_TTL_SECONDS,
        )
        deadline = time.monotonic() + FILL_WAIT_SECONDS
        result = None
        while time.monotonic() < deadline:
            raw = coordination.kv_get(_key("result", nonce))
            if raw:
                result = json.loads(raw)
                break
            await asyncio.sleep(TICK_SECONDS)
    finally:
        for name in (_pending_key(computer["id"], profile), _key("grant", nonce), _key("result", nonce)):
            coordination.kv_delete(name)
        coordination.lease_release(lease, nonce)
    if result is None:
        raise ComputerError(
            504, "fill_timed_out", "The computer's browser did not answer; its owner checks the filler."
        )
    error = result.get("error")
    if error:
        status, message = EXTENSION_REFUSALS.get(error, (502, "The filler could not complete the fill."))
        raise ComputerError(status, error if error in EXTENSION_REFUSALS else "filler_failed", message)
    return {"filled": True, "login_id": row["id"], "origin": row["origin"], "fields": result.get("filled") or []}


def _choose(computer: dict, site: str, login_id: str) -> dict:
    rows = _logins().list_for_computer(computer["id"])
    if login_id:
        for row in rows:
            if row["id"] == login_id:
                return row
        raise ComputerError(404, "login_not_found", "No such saved login on this computer.")
    if not site.strip():
        raise ComputerError(422, "site_required", "Say which site to sign in to, or give a login id.")
    origin = normalize_origin(site)
    matches = [row for row in rows if row["origin"] == origin]
    if not matches:
        raise ComputerError(404, "login_not_found", f"No login is saved on this computer for {origin}.")
    if len(matches) > 1:
        names = ", ".join(f"{row['username']} ({row['id']})" for row in matches)
        raise ComputerError(409, "login_ambiguous", f"Several logins are saved for {origin}: {names}. Pass a login id.")
    return matches[0]


def scrub_values(computer_id: str) -> list[str]:
    from urllib.parse import quote, quote_plus

    values: set[str] = set()
    for row in _logins().list_for_computer(computer_id):
        password = _password(row)
        if password:
            values |= {password, quote(password, safe=""), quote_plus(password), json.dumps(password)[1:-1]}
    return sorted((v for v in values if len(v) >= MIN_SCRUBBED_CHARS), key=len, reverse=True)


def scrub_data(data: Any, values: list[str]) -> Any:
    if isinstance(data, str):
        for value in values:
            if value in data:
                data = data.replace(value, REDACTED)
        return data
    if isinstance(data, list):
        return [scrub_data(item, values) for item in data]
    if isinstance(data, dict):
        return {key: scrub_data(item, values) for key, item in data.items()}
    return data


def blank_data(frame: dict) -> dict:
    return {
        key: item if key in FRAME_KEYS and not isinstance(item, (dict, list)) else _blank(item)
        for key, item in frame.items()
    }


def _blank(data: Any) -> Any:
    if isinstance(data, str):
        return UNCHECKED
    if isinstance(data, list):
        return [_blank(item) for item in data]
    if isinstance(data, dict):
        return {key: _blank(item) for key, item in data.items()}
    return data
