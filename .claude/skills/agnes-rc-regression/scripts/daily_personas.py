import argparse
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx


def expect(response: httpx.Response, what: str, codes: tuple[int, ...] = (200, 201, 204)) -> httpx.Response:
    if response.status_code not in codes:
        sys.exit(f"{what}: HTTP {response.status_code}")
    return response


def as_list(body: Any, key: str) -> list[dict]:
    if isinstance(body, dict):
        return list(body.get(key) or [])
    return list(body or [])


def write_private(path: Path, payload: dict) -> None:
    path.touch(mode=0o600)
    os.chmod(path, 0o600)
    path.write_text(json.dumps(payload))


def mint(admin: httpx.Client, anon: httpx.Client, email: str, label: str, admin_group: str | None) -> dict:
    user = expect(
        admin.post("/api/users", json={"email": email, "name": f"QA daily {label}", "send_invite": False}),
        f"create {label}",
    ).json()
    if admin_group:
        expect(
            admin.post(f"/api/admin/groups/{admin_group}/members", json={"email": email}),
            f"add {label} to Admin",
            (200, 201, 204, 409),
        )
    reset_url = expect(admin.post(f"/api/users/{user['id']}/reset-password"), f"reset {label}").json().get("reset_url")
    if not reset_url:
        sys.exit(f"reset {label}: the instance withheld the reset link")
    token = (parse_qs(urlsplit(reset_url).query).get("token") or [""])[0]
    password = secrets.token_urlsafe(18) + "aA1!"
    csrf = secrets.token_urlsafe(32)
    expect(
        anon.post(
            "/auth/password/reset/confirm",
            data={"email": email, "token": token, "password": password, "confirm_password": password},
            headers={"Cookie": f"web_csrf={csrf}", "X-CSRF-Token": csrf},
        ),
        f"confirm {label}",
        (200, 302, 303),
    )
    session = (
        expect(anon.post("/auth/password/login", json={"email": email, "password": password}), f"sign in {label}")
        .json()
        .get("access_token")
    )
    if not session:
        sys.exit(f"sign in {label}: no session token")
    return {"email": email, "user_id": user["id"], "session_token": session}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create the daily run's user and admin personas and store their sessions in a mode-0600 state file."
    )
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("daily_config.json"))
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    base = os.environ["AGNES_RC_URL"].rstrip("/")
    prefix = f"{config['persona_prefix']}-{args.run_id}-"
    personas = {}
    headers = {"Authorization": f"Bearer {os.environ['AGNES_RC_TOKEN']}"}
    with (
        httpx.Client(base_url=base, headers=headers, timeout=60) as admin,
        httpx.Client(base_url=base, timeout=60) as anon,
    ):
        groups = as_list(expect(admin.get("/api/admin/groups"), "list groups").json(), "groups")
        admin_group = next(g["id"] for g in groups if g["name"] == "Admin")
        personas["user"] = mint(admin, anon, f"{prefix}user@example.com", "user", None)
        personas["admin"] = mint(admin, anon, f"{prefix}admin@example.com", "admin", admin_group)
    write_private(args.out, {"run_id": args.run_id, "prefix": prefix, "url": base, "personas": personas})
    for label, persona in personas.items():
        write_private(
            args.out.with_name(f"persona-{label}.token.json"),
            {"server": base, "access_token": persona["session_token"]},
        )
    print("personas:", ", ".join(personas))


main()
