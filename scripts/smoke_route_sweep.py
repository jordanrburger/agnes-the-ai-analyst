#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

REPO = Path(__file__).resolve().parents[1]
CONFIG = Path(__file__).with_name("smoke-route-sweep.json")
TYPED_NOT_IMPLEMENTED = "requires_postgres_backend"
DUCKDB_BACKEND = "duckdb"
PROVIDER_NOT_OFFERED_STATUS = 404


def _spa_routes() -> dict:
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from app.web.page_registry import routes_document

    return routes_document()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    seconds: float


def _call(
    host: str, method: str, path: str, token: str, timeout: float, accept: str, payload: dict | None = None
) -> Answer:
    headers = {"Authorization": f"Bearer {token}", "Cookie": f"access_token={token}", "Accept": accept}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(host + path, data=data, headers=headers, method=method)
    started = time.monotonic()
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return Answer(response.status, response.read(), time.monotonic() - started)
    except urllib.error.HTTPError as error:
        return Answer(error.code, error.read(), time.monotonic() - started)


def _post_form(
    host: str, path: str, timeout: float, form: dict, cookie: str = "", csrf_header: str = ""
) -> tuple[Answer, str]:
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if cookie:
        headers["Cookie"] = cookie
    if csrf_header:
        headers["X-CSRF-Token"] = csrf_header
    request = urllib.request.Request(host + path, data=urlencode(form).encode(), headers=headers, method="POST")
    started = time.monotonic()
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return Answer(response.status, response.read(), time.monotonic() - started), ""
    except urllib.error.HTTPError as error:
        location = error.headers.get("Location", "")
        return Answer(error.code, error.read(), time.monotonic() - started), location


def _json(answer: Answer) -> dict:
    try:
        parsed = json.loads(answer.body)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _has_required_input(operation: dict) -> bool:
    return any(p.get("required") and p.get("in") in ("query", "header") for p in operation.get("parameters", []))


def _serves_html(operation: dict) -> bool:
    content = operation.get("responses", {}).get("200", {}).get("content") or {}
    return "text/html" in content


def collect_routes(spec: dict, spa_routes: dict, excluded: set[str]) -> dict[str, bool]:
    routes: dict[str, bool] = {}
    for path, item in spec.get("paths", {}).items():
        operation = item.get("get")
        if operation is None or "{" in path or _has_required_input(operation):
            continue
        routes[path] = _serves_html(operation)
    for route in spa_routes.get("routes", []):
        path = route["path"]
        if route.get("spa") and "{" not in path and not path.endswith("/$"):
            routes[path] = True
    return {path: html for path, html in sorted(routes.items()) if path not in excluded}


def ensure_analyst(host: str, admin_token: str, email: str, timeout: float) -> str | None:
    created = _call(
        host, "POST", "/api/users", admin_token, timeout, "application/json", {"email": email, "name": "Smoke Analyst"}
    )
    if created.status == 201:
        user_id = _json(created)["id"]
    elif created.status == 409:
        listed = json.loads(_call(host, "GET", "/api/users", admin_token, timeout, "application/json").body)
        user_id = next(row["id"] for row in listed if row["email"] == email)
    else:
        raise RuntimeError(f"POST /api/users answered {created.status}")
    admin_set = secrets.token_urlsafe(24)
    set_password = _call(
        host,
        "POST",
        f"/api/users/{user_id}/set-password",
        admin_token,
        timeout,
        "application/json",
        {"password": admin_set},
    )
    if set_password.status != 204:
        raise RuntimeError(f"POST /api/users/<id>/set-password answered {set_password.status}")
    csrf = secrets.token_urlsafe(32)
    signed_in, reset_location = _post_form(
        host,
        "/auth/password/login/web",
        timeout,
        {"email": email, "password": admin_set, "csrf_token": csrf},
        cookie=f"web_csrf={csrf}",
    )
    if signed_in.status == PROVIDER_NOT_OFFERED_STATUS:
        return None
    reset_token = (parse_qs(urlsplit(reset_location).query).get("token") or [""])[0]
    if signed_in.status != 303 or not reset_token:
        raise RuntimeError(f"POST /auth/password/login/web answered {signed_in.status} without a reset link")
    password = secrets.token_urlsafe(24)
    confirmed, _ = _post_form(
        host,
        "/auth/password/reset/confirm",
        timeout,
        {"email": email, "token": reset_token, "password": password, "confirm_password": password},
        cookie=f"web_csrf={csrf}",
        csrf_header=csrf,
    )
    if confirmed.status != 302:
        raise RuntimeError(f"POST /auth/password/reset/confirm answered {confirmed.status}")
    issued = _call(host, "POST", "/auth/token", "", timeout, "application/json", {"email": email, "password": password})
    if issued.status == PROVIDER_NOT_OFFERED_STATUS:
        return None
    if issued.status != 200:
        raise RuntimeError(f"POST /auth/token answered {issued.status}")
    return _json(issued)["access_token"]


def is_server_error(answer: Answer, expected_status: int | None, app_state_backend: str) -> bool:
    if answer.status < 500 or answer.status == expected_status:
        return False
    typed_not_implemented = answer.status == 501 and _json(answer).get("error") == TYPED_NOT_IMPLEMENTED
    return not (typed_not_implemented and app_state_backend == DUCKDB_BACKEND)


def sweep(
    host: str,
    identity: str,
    token: str,
    routes: dict[str, bool],
    expected: dict[str, int],
    app_state_backend: str,
    timeout: float,
) -> list[str]:
    failures: list[str] = []
    started = time.monotonic()
    for path, html in routes.items():
        accept = "text/html" if html else "application/json"
        try:
            answer = _call(host, "GET", path, token, timeout, accept)
        except (TimeoutError, urllib.error.URLError, ConnectionError) as error:
            failures.append(f"  FAIL {identity} GET {path}: {error}")
            continue
        if is_server_error(answer, expected.get(path), app_state_backend):
            failures.append(f"  FAIL {identity} GET {path}: HTTP {answer.status} ({answer.seconds:.2f}s)")
    still_signed_in = _call(host, "GET", "/api/me", token, timeout, "application/json")
    if still_signed_in.status != 200:
        failures.append(f"  FAIL {identity} signed out during the sweep: GET /api/me answered {still_signed_in.status}")
    print(
        f"  route sweep as {identity}: {len(routes)} routes in {time.monotonic() - started:.1f}s, {len(failures)} failures"
    )
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="GET every parameter-free OpenAPI and SPA route as admin and as analyst; fail on any unexpected 5xx."
    )
    parser.add_argument("host")
    parser.add_argument(
        "--app-state-backend",
        default="postgres",
        help="app-state backend the instance runs; the typed 501 requires_postgres_backend passes only on duckdb",
    )
    args = parser.parse_args()
    host = args.host.rstrip("/")
    admin_token = os.environ.get("SMOKE_ADMIN_TOKEN", "")
    if not admin_token:
        print("  FAIL route sweep: SMOKE_ADMIN_TOKEN is not set")
        return 1
    config = json.loads(CONFIG.read_text())
    timeout = float(config["timeout_seconds"])
    spec_answer = _call(host, "GET", "/openapi.json", admin_token, timeout, "application/json")
    if spec_answer.status != 200:
        print(f"  FAIL route sweep: GET /openapi.json answered {spec_answer.status}")
        return 1
    routes = collect_routes(json.loads(spec_answer.body), _spa_routes(), set(config["exclude"]))
    try:
        analyst_token = ensure_analyst(host, admin_token, config["analyst_email"], timeout)
    except (RuntimeError, KeyError, StopIteration, ValueError) as error:
        print(f"  FAIL route sweep: could not sign in an analyst: {error!r}")
        return 1
    expected = {path: int(entry["status"]) for path, entry in config["expect"].items()}
    failures = sweep(host, "admin", admin_token, routes, expected, args.app_state_backend, timeout)
    if analyst_token is None:
        print("  SKIP route sweep as analyst: the password provider is not offered on this instance")
    else:
        failures += sweep(host, "analyst", analyst_token, routes, expected, args.app_state_backend, timeout)
    for line in failures:
        print(line)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
