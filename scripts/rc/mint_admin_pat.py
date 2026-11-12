#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_FAILED = 1
STATE_FILE_NAME = "stack.env"
EMAIL_KEY = "AGNES_RC_ADMIN_EMAIL"
PASSWORD_KEY = "AGNES_RC_ADMIN_PASSWORD"
LOGIN_PATH = "/auth/password/login"
TOKEN_PATH = "/auth/tokens"
TOKEN_NAME = "rc-regression"
TOKEN_TTL_DAYS = 1
HTTP_TIMEOUT_S = 30.0
PORT_KEY = "AGNES_RC_PORT"

PostJson = Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]]


class MintError(Exception):
    pass


def state_file_path() -> Path:
    base = os.environ.get("AGNES_RC_STATE_DIR") or os.path.join(
        os.environ.get("RUNNER_TEMP") or os.environ.get("TMPDIR") or "/tmp", "agnes-rc-stack"
    )
    return Path(base) / STATE_FILE_NAME


def seeded_credentials(state_file: Path) -> tuple[str, str]:
    try:
        lines = state_file.read_text().splitlines()
    except OSError as exc:
        raise MintError(f"cannot read the stack state file {state_file}: run stack.sh up first") from exc
    values = dict(line.split("=", 1) for line in lines if "=" in line)
    try:
        return values[EMAIL_KEY], values[PASSWORD_KEY]
    except KeyError as exc:
        raise MintError(f"{state_file} does not define {exc.args[0]}") from exc


def stack_url(state_file: Path) -> str:
    try:
        lines = state_file.read_text().splitlines()
    except OSError as exc:
        raise MintError(f"cannot read the stack state file {state_file}: run stack.sh up first") from exc
    values = dict(line.split("=", 1) for line in lines if "=" in line)
    try:
        return f"http://127.0.0.1:{values[PORT_KEY]}"
    except KeyError as exc:
        raise MintError(f"{state_file} does not define {exc.args[0]}") from exc


def post_json(url: str, body: dict[str, Any], headers: dict[str, str], timeout_s: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise MintError(f"POST {url.rsplit('/', 2)[-2]}/{url.rsplit('/', 1)[-1]} answered {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise MintError(f"POST {url} failed: {type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise MintError("the answer was not a JSON object")
    return data


def mint(base_url: str, email: str, password: str, *, post: PostJson = post_json) -> str:
    base = base_url.rstrip("/")
    login = post(f"{base}{LOGIN_PATH}", {"email": email, "password": password}, {}, HTTP_TIMEOUT_S)
    session = login.get("access_token")
    if not isinstance(session, str) or not session:
        raise MintError("login did not return an access token")
    created = post(
        f"{base}{TOKEN_PATH}",
        {"name": TOKEN_NAME, "expires_in_days": TOKEN_TTL_DAYS},
        {"Authorization": f"Bearer {session}"},
        HTTP_TIMEOUT_S,
    )
    token = created.get("token")
    if not isinstance(token, str) or not token:
        raise MintError("token creation did not return a token")
    return token


def write_env(path: Path, base_url: str, token: str) -> None:
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        raise MintError(f"cannot open {path} for writing (a symlink is refused): {exc.strerror}") from exc
    with os.fdopen(descriptor, "w") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.truncate(0)
        handle.write(f"AGNES_RC_URL={base_url.rstrip('/')}\nAGNES_RC_TOKEN={token}\n")


def main(argv: Sequence[str] | None = None, *, post: PostJson = post_json) -> int:
    parser = argparse.ArgumentParser(description="Mint an admin PAT on the ephemeral stack and write an env file.")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--state", type=Path, default=None)
    parser.add_argument("--url", default=os.environ.get("AGNES_RC_URL") or None)
    args = parser.parse_args(argv)
    try:
        state = args.state or state_file_path()
        email, password = seeded_credentials(state)
        url = args.url or stack_url(state)
        token = mint(url, email, password, post=post)
        write_env(args.out, url, token)
    except MintError as exc:
        print(f"mint_admin_pat: {exc}", file=sys.stderr)
        return EXIT_FAILED
    print(f"wrote {args.out}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
