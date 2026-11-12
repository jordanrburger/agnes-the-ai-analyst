import argparse
import json
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx


def expect(response: httpx.Response, what: str, codes: tuple[int, ...] = (200, 201, 204)) -> httpx.Response:
    if response.status_code not in codes:
        sys.exit(f"{what}: HTTP {response.status_code}")
    return response


def as_list(body: object, key: str) -> list[dict]:
    if isinstance(body, dict):
        return list(body.get(key) or [])
    return list(body or [])


def ensure_local_admin(admin: httpx.Client, email: str, users: dict[str, dict]) -> None:
    if email not in users:
        users[email] = expect(
            admin.post("/api/users", json={"email": email, "name": "RC regression uiadmin", "send_invite": False}),
            "create local admin",
        ).json()
    groups = as_list(expect(admin.get("/api/admin/groups"), "list groups").json(), "groups")
    admin_group = next(g["id"] for g in groups if g["name"] == "Admin")
    expect(
        admin.post(f"/api/admin/groups/{admin_group}/members", json={"email": email}),
        "add local admin to Admin",
        (200, 201, 204, 409),
    )
    memberships = expect(
        admin.get(f"/api/admin/users/{users[email]['id']}/memberships"), "read local admin memberships"
    ).json()
    if admin_group not in {m.get("group_id") for m in as_list(memberships, "memberships")}:
        sys.exit("local admin is not a member of the Admin group")


def mint(
    base_url: str, admin: httpx.Client, anon: httpx.Client, prefix: str, ttl_days: int, users: dict[str, dict]
) -> dict:
    personas = {}
    for email, user in sorted(users.items()):
        key = email[len(prefix) :].split("@")[0]
        reset_url = expect(admin.post(f"/api/users/{user['id']}/reset-password"), f"reset {key}").json()["reset_url"]
        token = (parse_qs(urlsplit(reset_url).query).get("token") or [""])[0]
        password = secrets.token_urlsafe(18) + "aA1!"
        csrf = secrets.token_urlsafe(32)
        expect(
            anon.post(
                "/auth/password/reset/confirm",
                data={"email": email, "token": token, "password": password, "confirm_password": password},
                headers={"Cookie": f"web_csrf={csrf}", "X-CSRF-Token": csrf},
            ),
            f"reset confirm {key}",
            (200, 302, 303),
        )
        session = (
            expect(anon.post("/auth/password/login", json={"email": email, "password": password}), f"login {key}")
            .json()
            .get("access_token")
        )
        if not session:
            sys.exit(f"login {key}: no access_token")
        with httpx.Client(base_url=base_url, headers={"Authorization": f"Bearer {session}"}, timeout=60) as client:
            pat = expect(
                client.post("/auth/tokens", json={"name": f"{prefix}{key}-state", "expires_in_days": ttl_days}),
                f"PAT {key}",
            ).json()
        personas[key] = {
            "email": email,
            "user_id": user["id"],
            "password": password,
            "session_token": session,
            "pat": pat["token"],
            "pat_id": pat["id"],
            "is_admin": key == "uiadmin",
        }
    return personas


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Mint credentials for every seeded rcqa-<run_id>- persona (plus a local admin 'uiadmin') "
        "into a 0600 state file. Reads AGNES_RC_URL and AGNES_RC_TOKEN; prints persona keys only."
    )
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--pat-ttl-days", type=int, default=7)
    args = parser.parse_args()
    base_url = os.environ["AGNES_RC_URL"].rstrip("/")
    prefix = f"rcqa-{args.run_id}-".lower()
    with (
        httpx.Client(
            base_url=base_url, headers={"Authorization": f"Bearer {os.environ['AGNES_RC_TOKEN']}"}, timeout=60
        ) as admin,
        httpx.Client(base_url=base_url, timeout=60) as anon,
    ):
        listed = as_list(
            expect(admin.get("/api/users", params={"search": prefix, "limit": 1000}), "list users").json(), "users"
        )
        users = {u["email"]: u for u in listed if u["email"].startswith(prefix)}
        if not users:
            sys.exit(f"no users with prefix {prefix}: seed first")
        ensure_local_admin(admin, f"{prefix}uiadmin@example.com", users)
        personas = mint(base_url, admin, anon, prefix, args.pat_ttl_days, users)
    args.out.touch(mode=0o600)
    os.chmod(args.out, 0o600)
    args.out.write_text(json.dumps({"run_id": args.run_id, "url": base_url, "personas": personas}, indent=1))
    print("personas:", ", ".join(sorted(personas)))


if __name__ == "__main__":
    main()
