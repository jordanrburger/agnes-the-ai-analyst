from __future__ import annotations

import argparse
import logging
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

from src.db_pg import get_engine
from src.sql_ident import quote_ident, quote_literal

ROLE = "agnes_debug_ro"
NAME_RE = re.compile(r"^[a-z][a-z0-9]{0,15}$")
LOGIN_RE = re.compile(r"^dbg_[a-z][a-z0-9]{0,15}_[0-9]{14}$")
MAX_HOURS = 72
SESSION_SETTINGS = {
    "default_transaction_read_only": "on",
    "statement_timeout": "30s",
    "idle_in_transaction_session_timeout": "60s",
    "lock_timeout": "5s",
}
IDLE_SESSION_TIMEOUT = ("idle_session_timeout", "30min")

logger = logging.getLogger("agnes.debug_access")


def _drop_login(conn: sa.Connection, login: str) -> None:
    conn.exec_driver_sql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (login,))
    conn.exec_driver_sql(f"DROP OWNED BY {quote_ident(login)}")
    conn.exec_driver_sql(f"DROP ROLE {quote_ident(login)}")


def _drop_expired(conn: sa.Connection) -> None:
    rows = conn.exec_driver_sql(
        "SELECT rolname FROM pg_roles WHERE rolname LIKE 'dbg\\_%%' AND rolvaliduntil < now()"
    ).fetchall()
    for (login,) in rows:
        if LOGIN_RE.match(login):
            _drop_login(conn, login)
            logger.info("dropped expired debug login %s", login)


def _session_settings(conn: sa.Connection) -> dict[str, str]:
    settings = dict(SESSION_SETTINGS)
    if int(conn.exec_driver_sql("SHOW server_version_num").scalar()) >= 140000:
        settings[IDLE_SESSION_TIMEOUT[0]] = IDLE_SESSION_TIMEOUT[1]
    return settings


def grant(hours: int, name: str) -> int:
    if not NAME_RE.match(name):
        raise SystemExit("--name must be 1-16 lowercase letters or digits, starting with a letter")
    if not 1 <= hours <= MAX_HOURS:
        raise SystemExit(f"--hours must be between 1 and {MAX_HOURS}")
    engine = get_engine()
    now = datetime.now(timezone.utc)
    login = f"dbg_{name}_{now:%Y%m%d%H%M%S}"
    password = secrets.token_urlsafe(24)
    valid_until = now + timedelta(hours=hours)
    with engine.begin() as conn:
        if conn.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).first() is None:
            raise SystemExit(f"role {ROLE} does not exist: the database is not at the revision that creates it")
        _drop_expired(conn)
        conn.exec_driver_sql(
            f"CREATE ROLE {quote_ident(login)} LOGIN PASSWORD {quote_literal(password)} "
            f"VALID UNTIL {quote_literal(f'{valid_until:%Y-%m-%d %H:%M:%S}+00')} CONNECTION LIMIT 2 IN ROLE {ROLE}"
        )
        for setting, value in _session_settings(conn).items():
            conn.exec_driver_sql(f"ALTER ROLE {quote_ident(login)} SET {setting} = {quote_literal(value)}")
        conn.exec_driver_sql(
            f"COMMENT ON ROLE {quote_ident(login)} IS {quote_literal(f'until {valid_until:%Y-%m-%d %H:%M}Z')}"
        )
    logger.info("granted debug login %s until %s", login, f"{valid_until:%Y-%m-%d %H:%M}Z")
    print(f"login:    {login}")
    print(f"password: {password}")
    print(f"expires:  {valid_until:%Y-%m-%d %H:%M} UTC")
    print(f"database: {engine.url.database}  schema: agnes_debug (views)")
    print(
        f"connect:  docker compose exec postgres psql -h postgres -U {login} -d {engine.url.database}"
        "   (the loopback socket skips the password, the host name does not)"
    )
    return 0


def revoke(login: str) -> int:
    if not LOGIN_RE.match(login):
        raise SystemExit("not a debug login name")
    with get_engine().begin() as conn:
        _drop_login(conn, login)
    logger.info("revoked debug login %s", login)
    return 0


def list_logins() -> int:
    with get_engine().begin() as conn:
        _drop_expired(conn)
        rows = conn.exec_driver_sql(
            "SELECT r.rolname, r.rolvaliduntil, coalesce(a.sessions, 0) FROM pg_roles r "
            "LEFT JOIN (SELECT usename, count(*) AS sessions FROM pg_stat_activity GROUP BY usename) a "
            "ON a.usename = r.rolname WHERE r.rolname LIKE 'dbg\\_%%' ORDER BY r.rolname"
        ).fetchall()
    if not rows:
        print("no debug logins")
    for rolname, until, sessions in rows:
        print(f"{rolname}  valid until {until:%Y-%m-%d %H:%M}Z  sessions={sessions}")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    parser = argparse.ArgumentParser(
        prog="python -m scripts.debug_access",
        description="Short-lived read-only database logins for debugging an instance.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    grant_p = sub.add_parser("grant", help="create a short-lived read-only login")
    grant_p.add_argument("--name", required=True, help="who will use it, lowercase letters and digits")
    grant_p.add_argument("--hours", type=int, default=8)
    revoke_p = sub.add_parser("revoke", help="drop a debug login now")
    revoke_p.add_argument("login")
    sub.add_parser("list", help="show debug logins and drop the expired ones")
    args = parser.parse_args(argv)
    if args.command == "grant":
        return grant(args.hours, args.name)
    if args.command == "revoke":
        return revoke(args.login)
    return list_logins()


if __name__ == "__main__":
    sys.exit(main())
