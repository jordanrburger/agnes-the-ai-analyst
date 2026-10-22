from __future__ import annotations

import argparse
import getpass
import re
import sys
from typing import Any

from src.service_accounts import SERVICE_ACCOUNT_KIND
from src.user_identity import normalize_email

LABEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _operator() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return "unknown"


def _audit(action: str, account: dict[str, Any], **params: Any) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action=action,
        resource=f"user:{account['id']}",
        params={"email": account["email"], "operator": _operator(), **params},
        client_kind="system",
    )


def _find(email: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    return users_repo().get_by_email_ci(normalize_email(email))


def _protect(email: str, label: str) -> int:
    from src.repositories import users_repo

    if not LABEL_PATTERN.match(label):
        print("managed_identity: label must be 1-64 letters, digits, '.', '_' or '-'", file=sys.stderr)
        return 2
    account = _find(email)
    if account is None:
        print(f"managed_identity: no account with email {normalize_email(email)!r}", file=sys.stderr)
        return 1
    if account.get("kind") != SERVICE_ACCOUNT_KIND:
        print("managed_identity: only a service account can be protected", file=sys.stderr)
        return 2
    previous = account.get("managed_by")
    if previous == label:
        print(f"managed_identity: {account['email']} is already protected as {label}")
        return 0
    users_repo().set_managed_by(account["id"], label)
    _audit("identity.protected", account, label=label, previous_label=previous)
    print(f"managed_identity: {account['email']} is now protected as {label}")
    return 0


def _release(email: str) -> int:
    from src.repositories import users_repo

    account = _find(email)
    if account is None:
        print(f"managed_identity: no account with email {normalize_email(email)!r}", file=sys.stderr)
        return 1
    previous = account.get("managed_by")
    if not previous:
        print(f"managed_identity: {account['email']} is not protected")
        return 0
    users_repo().set_managed_by(account["id"], None)
    _audit("identity.released", account, label=previous)
    print(f"managed_identity: {account['email']} is no longer protected")
    return 0


def _list() -> int:
    from src.repositories import users_repo

    rows = users_repo().list_protected()
    for row in rows:
        state = "active" if row["active"] else "deactivated"
        print(f"{row['id']}\t{row['email']}\t{row['managed_by']}\t{state}")
    if not rows:
        print("managed_identity: no protected identities")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.managed_identity")
    commands = parser.add_subparsers(dest="command", required=True)
    protect = commands.add_parser("protect")
    protect.add_argument("--email", required=True)
    protect.add_argument("--label", required=True)
    release = commands.add_parser("release")
    release.add_argument("--email", required=True)
    commands.add_parser("list")
    return parser


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    from src.repositories import use_pg

    if not use_pg():
        print("managed_identity: protected identities need the Postgres app-state backend", file=sys.stderr)
        return 2
    if args.command == "protect":
        return _protect(args.email, args.label)
    if args.command == "release":
        return _release(args.email)
    return _list()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
