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


def create(admin: httpx.Client, email: str, label: str, domain: str) -> dict:
    response = admin.post("/api/users", json={"email": email, "name": f"QA daily {label}", "send_invite": False})
    if response.status_code in (403, 409) and "domain" in response.text:
        sys.exit(
            f"create {label}: HTTP {response.status_code}, {domain} is outside this instance's sign-in domains. "
            "Set persona_domain in daily_config.json (or pass --persona-domain) to a domain the instance allows "
            "for password sign-in, then run this again. Nothing was created."
        )
    return expect(response, f"create {label}").json()


def mint(admin: httpx.Client, anon: httpx.Client, user: dict, label: str, admin_group: str | None) -> dict:
    email = user["email"]
    if admin_group:
        expect(
            admin.post(f"/api/admin/groups/{admin_group}/members", json={"email": email}),
            f"add {label} to Admin",
            (200, 201, 204, 409),
        )
    reset = admin.post(f"/api/users/{user['id']}/reset-password")
    if reset.status_code == 409 and "link_needs_super_admin" in reset.text:
        sys.exit(f"reset {label}: super admin mode is on; run the daily setup signed in as a super admin")
    reset_url = expect(reset, f"reset {label}").json().get("reset_url")
    if not reset_url:
        sys.exit(
            f"reset {label}: the instance withheld the reset link; with super admin mode on, sign in as a super admin"
        )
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
    parser.add_argument(
        "--persona-domain", help="Email domain of the personas; overrides persona_domain in the config."
    )
    args = parser.parse_args()
    if args.out.exists():
        sys.exit(
            f"{args.out} exists from an earlier setup with this run directory: run daily_cleanup.py with it, "
            "or start a new run directory and run id"
        )
    config = json.loads(args.config.read_text())
    domain = args.persona_domain or config.get("persona_domain") or "example.com"
    base = os.environ["AGNES_RC_URL"].rstrip("/")
    prefix = f"{config['persona_prefix']}-{args.run_id}-"
    personas: dict[str, dict] = {}
    state = {"run_id": args.run_id, "prefix": prefix, "url": base, "personas": personas}
    headers = {"Authorization": f"Bearer {os.environ['AGNES_RC_TOKEN']}"}
    with (
        httpx.Client(base_url=base, headers=headers, timeout=60) as admin,
        httpx.Client(base_url=base, timeout=60) as anon,
    ):
        groups = as_list(expect(admin.get("/api/admin/groups"), "list groups").json(), "groups")
        admin_group = next(g["id"] for g in groups if g["name"] == "Admin")
        created: list[dict] = []
        try:
            for label, group in (("user", None), ("admin", admin_group)):
                user = create(admin, f"{prefix}{label}@{domain}", label, domain)
                created.append(user)
                personas[label] = {"email": user["email"], "user_id": user["id"]}
                write_private(args.out, state)
                personas[label] = mint(admin, anon, user, label, group)
                write_private(args.out, state)
        except SystemExit as stop:
            for user in created:
                code = admin.delete(f"/api/users/{user['id']}", params={"hard": "true"}).status_code
                print(f"rolled back {user['email']}: HTTP {code}", file=sys.stderr)
                if code in (200, 204, 404):
                    personas.pop(next(k for k, v in personas.items() if v["user_id"] == user["id"]), None)
            if personas:
                write_private(args.out, state)
                print(f"left for daily_cleanup.py: {', '.join(personas)}", file=sys.stderr)
            elif created:
                args.out.unlink(missing_ok=True)
            raise stop
    write_private(args.out, state)
    for label, persona in personas.items():
        write_private(
            args.out.with_name(f"persona-{label}.token.json"),
            {"server": base, "access_token": persona["session_token"]},
        )
    print("personas:", ", ".join(personas))


main()
