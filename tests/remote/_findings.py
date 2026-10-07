from __future__ import annotations

import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, TypeVar
from urllib.parse import parse_qs, urlsplit

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import RemoteConfig
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
NO_TOOLS_PROMPT = "You are a test agent. Follow the user's instruction literally. Never call tools."
TOOLS_PROMPT = "You are a test agent. Follow the user's instruction literally, calling tools when asked."
SCRIPT_SRC = re.compile(r"<script[^>]+src=[\"']([^\"']+)[\"']")


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    value = float(raw) if raw else default
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {raw!r}")
    return value


AUDIT_SETTLE_S = _seconds("AGNES_RC_AUDIT_SETTLE_S", 10.0)
BUDGET_REFUSAL_S = _seconds("AGNES_RC_BUDGET_REFUSAL_S", 30.0)


@dataclass
class Throwaway:
    email: str
    user_id: str
    password: str = field(repr=False)
    session_token: str | None = field(default=None, repr=False)


def _delete(client: RemoteClient, path: str) -> Callable[[], None]:
    def run() -> None:
        response = client.delete(path)
        if response.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(response))

    return run


def create_throwaway_user(
    admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig, key: str, *, invite: bool
) -> Throwaway:
    email = cfg.persona_email(key)
    response = admin.post("/api/users", json={"email": email, "name": f"RC regression {key}", "send_invite": invite})
    assert response.status_code == 201, f"setup: create throwaway user {key}; {brief(response)}"
    body = json_or_none(response) or {}
    user = Throwaway(email=email, user_id=body["id"], password=secrets.token_urlsafe(24))
    seeder.register_cleanup(f"user {key} ({user.user_id})", _delete(admin, f"/api/users/{user.user_id}?hard=true"))
    if invite:
        token = (parse_qs(urlsplit(body.get("invite_url") or "").query).get("token") or [""])[0]
        assert token, f"setup: invite for throwaway user {key} carries no setup token"
        with RemoteClient(cfg.base_url, None, cfg.http_timeout_s) as anonymous:
            setup = anonymous.post(
                "/auth/password/setup", json={"email": email, "token": token, "password": user.password}
            )
        assert setup.status_code == 200, f"setup: password setup for {key}; {brief(setup)}"
        user.session_token = (json_or_none(setup) or {}).get("access_token")
        assert user.session_token, f"setup: password setup for {key} returned no session"
    else:
        set_pw = admin.post(f"/api/users/{user.user_id}/set-password", json={"password": user.password})
        assert set_pw.status_code == 204, f"setup: admin set-password for {key}; {brief(set_pw)}"
    return user


def create_group(admin: RemoteClient, seeder: Seeder, cfg: RemoteConfig, suffix: str, members: list[str]) -> str:
    response = admin.post(
        "/api/admin/groups",
        json={"name": f"{cfg.prefix}{suffix}", "description": "RC regression group, safe to delete"},
    )
    assert response.status_code == 201, f"setup: create group {suffix}; {brief(response)}"
    group_id = (json_or_none(response) or {})["id"]
    seeder.register_cleanup(f"group {suffix} ({group_id})", _delete(admin, f"/api/admin/groups/{group_id}"))
    for email in members:
        added = admin.post(f"/api/admin/groups/{group_id}/members", json={"email": email})
        assert added.status_code == 201, f"setup: add member to group {suffix}; {brief(added)}"
    return group_id


def grant(admin: RemoteClient, seeder: Seeder, group_id: str, resource_type: str, resource_id: str) -> str:
    body = {"group_id": group_id, "resource_type": resource_type, "resource_id": resource_id}
    if resource_type == "data_package":
        body["requirement"] = "available"
    response = admin.post("/api/admin/grants", json=body)
    assert response.status_code == 201, f"setup: grant {resource_type}; {brief(response)}"
    grant_id = (json_or_none(response) or {})["id"]
    seeder.register_cleanup(f"grant ({grant_id})", _delete(admin, f"/api/admin/grants/{grant_id}"))
    return grant_id


def create_agent(
    owner: RemoteClient, seeder: Seeder, cfg: RemoteConfig, suffix: str, *, system_prompt: str = NO_TOOLS_PROMPT
) -> dict | None:
    slug = f"{cfg.slug_prefix}{suffix}"[:64].rstrip("-")
    response = owner.post(
        "/api/v1/agents",
        json={
            "name": f"{cfg.prefix}{suffix}",
            "slug": slug,
            "description": "RC regression agent, safe to delete",
            "system_prompt": system_prompt,
        },
    )
    if response.status_code in (403, 404, 501):
        return None
    assert response.status_code == 201, f"setup: create agent {suffix}; {brief(response)}"
    body = json_or_none(response) or {}
    seeder.register_cleanup(f"agent {suffix} ({body['id']})", _delete(owner, f"/api/v1/agents/{body['id']}"))
    return {"id": body["id"], "slug": body.get("slug") or slug}


def feature_flag(admin: RemoteClient, name: str) -> dict | None:
    response = admin.get("/api/admin/server-config")
    if response.status_code != 200:
        return None
    flags = (json_or_none(response) or {}).get("feature_flags") or []
    return next((f for f in flags if isinstance(f, dict) and f.get("name") == name), None)


def overlay_value(admin: RemoteClient, section: str, key: str) -> tuple[bool, Any]:
    response = admin.get("/api/admin/server-config/overlay")
    assert response.status_code == 200, f"setup: read server-config overlay; {brief(response)}"
    body = json_or_none(response) or {}
    sections = body.get("sections", body) if isinstance(body, dict) else {}
    values = sections.get(section) if isinstance(sections, dict) else None
    if not isinstance(values, dict) or key not in values:
        return False, None
    return True, values[key]


def set_overlay_value(admin: RemoteClient, section: str, key: str, value: Any) -> None:
    response = admin.post("/api/admin/server-config", json={"sections": {section: {key: value}}})
    assert response.status_code == 200, f"server-config write {section}.{key}; {brief(response)}"


T = TypeVar("T")


def wait_until(probe: Callable[[], T], done: Callable[[T], bool], timeout_s: float, interval_s: float) -> T:  # noqa: UP047
    deadline = time.monotonic() + timeout_s
    while True:
        value = probe()
        if done(value) or time.monotonic() > deadline:
            return value
        time.sleep(interval_s)


class _ElementFinder(HTMLParser):
    def __init__(self, element_id: str) -> None:
        super().__init__(convert_charrefs=True)
        self.element_id = element_id
        self.stack: list[tuple[str, dict[str, str]]] = []
        self.ancestors: list[tuple[str, dict[str, str]]] | None = None
        self.depth: int | None = None
        self.text: list[str] = []
        self.anchors: list[tuple[str, str]] = []
        self._anchor: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: v or "" for k, v in attrs}
        if tag == "a":
            self._anchor = (values.get("href", ""), [])
        if tag in VOID_TAGS:
            return
        if self.ancestors is None and values.get("id") == self.element_id:
            self.ancestors = list(self.stack)
            self.depth = len(self.stack)
        self.stack.append((tag, values))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._anchor is not None:
            self.anchors.append((self._anchor[0], " ".join("".join(self._anchor[1]).split())))
            self._anchor = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if self.depth is not None and len(self.stack) <= self.depth:
            self.depth = -1

    def handle_data(self, data: str) -> None:
        if self._anchor is not None:
            self._anchor[1].append(data)
        if self.depth is not None and self.depth >= 0 and len(self.stack) > self.depth:
            self.text.append(data)


@dataclass
class ParsedElement:
    found: bool
    ancestors: list[tuple[str, dict[str, str]]]
    text: str


def find_element(html: str, element_id: str) -> ParsedElement:
    finder = _ElementFinder(element_id)
    finder.feed(html)
    finder.close()
    return ParsedElement(
        found=finder.ancestors is not None,
        ancestors=finder.ancestors or [],
        text=" ".join("".join(finder.text).split()),
    )


def anchors(html: str) -> list[tuple[str, str]]:
    finder = _ElementFinder("\0")
    finder.feed(html)
    finder.close()
    return finder.anchors


def js_function_body(source: str, name: str) -> str | None:
    marker = f"function {name}("
    start = source.find(marker)
    if start < 0:
        return None
    open_brace = source.find("{", start)
    if open_brace < 0:
        return None
    depth = 0
    for index in range(open_brace, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[open_brace : index + 1]
    return None


def script_sources(html: str) -> list[str]:
    return SCRIPT_SRC.findall(html)
