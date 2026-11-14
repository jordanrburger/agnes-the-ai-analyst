from __future__ import annotations

import argparse
import logging
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa

ROLE = "agnes_debug_ro"
LOGIN_PREFIX = "dbg_"
NAME_RE = re.compile(r"^[a-z][a-z0-9]{0,15}$")
LOGIN_RE = re.compile(r"^dbg_[a-z][a-z0-9]{0,15}_[0-9]{12}$")
TABLE_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
DENIED_TABLE_RE = re.compile(
    r"secret|token|credential|password|oauth|_codes$|^users$|^user_|phone|email|identit|audit_log|"
    r"^chat_|^corpus_chunks$|^memory_|^claims$|^nodes$|^edges$|llm_|voice_|^session_|^artifact_|embedding|facts_"
)
MAX_HOURS = 72
SESSION_SETTINGS = {
    "default_transaction_read_only": "on",
    "statement_timeout": "'30s'",
    "idle_in_transaction_session_timeout": "'60s'",
    "lock_timeout": "'5s'",
}

logger = logging.getLogger("agnes.debug_access")


def _engine() -> sa.Engine:
    url = os.environ.get("DATABASE_URL") or os.environ.get("AGNES_DB_URL")
    if not url:
        raise SystemExit("set DATABASE_URL (run this inside the app container)")
    return sa.create_engine(url)


def _drop_login(conn: sa.Connection, login: str) -> None:
    conn.exec_driver_sql(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s",
        (login,),
    )
    conn.exec_driver_sql(f'DROP OWNED BY "{login}"')
    conn.exec_driver_sql(f'DROP ROLE "{login}"')


def _expired_logins(conn: sa.Connection) -> list[str]:
    rows = conn.exec_driver_sql(
        "SELECT rolname FROM pg_roles WHERE rolname LIKE 'dbg\\_%%' AND rolvaliduntil IS NOT NULL AND rolvaliduntil < now()"
    )
    return [name for (name,) in rows if LOGIN_RE.match(name)]


def _drop_expired(conn: sa.Connection) -> None:
    for login in _expired_logins(conn):
        _drop_login(conn, login)
        logger.info("dropped expired debug login %s", login)


def _require_role(conn: sa.Connection) -> None:
    exists = conn.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).first()
    if exists is None:
        raise SystemExit(f"role {ROLE} does not exist: the database is not at the revision that creates it")


def _check_extra(conn: sa.Connection, table: str) -> None:
    if not TABLE_RE.match(table) or DENIED_TABLE_RE.search(table):
        raise SystemExit(f"table {table!r} holds content or secrets and cannot be granted to a debug login")
    found = conn.exec_driver_sql(
        "SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = %s", (table,)
    ).first()
    if found is None:
        raise SystemExit(f"table {table!r} does not exist")


def grant(hours: int, name: str, extra: list[str], reason: str) -> int:
    if not NAME_RE.match(name):
        raise SystemExit("--name must be 1-16 lowercase letters or digits, starting with a letter")
    if not 1 <= hours <= MAX_HOURS:
        raise SystemExit(f"--hours must be between 1 and {MAX_HOURS}")
    if extra and not reason:
        raise SystemExit("--extra needs --reason")
    engine = _engine()
    now = datetime.now(timezone.utc)
    login = f"{LOGIN_PREFIX}{name}_{now:%Y%m%d%H%M}"
    password = secrets.token_urlsafe(24)
    valid_until = now + timedelta(hours=hours)
    with engine.begin() as conn:
        _require_role(conn)
        _drop_expired(conn)
        for table in extra:
            _check_extra(conn, table)
        conn.exec_driver_sql(
            f"CREATE ROLE \"{login}\" LOGIN PASSWORD '{password}' "
            f"VALID UNTIL '{valid_until:%Y-%m-%d %H:%M:%S}+00' CONNECTION LIMIT 2 IN ROLE {ROLE}"
        )
        for setting, value in SESSION_SETTINGS.items():
            conn.exec_driver_sql(f'ALTER ROLE "{login}" SET {setting} = {value}')
        for table in extra:
            conn.exec_driver_sql(f'GRANT SELECT ON public."{table}" TO "{login}"')
        label = f"until {valid_until:%Y-%m-%d %H:%M}Z extra={','.join(extra) or '-'} reason={reason or '-'}"
        conn.exec_driver_sql(f"COMMENT ON ROLE \"{login}\" IS '{label.replace(chr(39), '')}'")
    logger.info("granted debug login %s %s", login, label)
    url = engine.url
    print(f"login:    {login}")
    print(f"password: {password}")
    print(f"expires:  {valid_until:%Y-%m-%d %H:%M} UTC")
    print(f"database: {url.database}  schema: agnes_debug (views)")
    print(
        f"connect:  docker compose exec postgres psql -h postgres -U {login} -d {url.database}"
        "   (the loopback socket skips the password, the host name does not)"
    )
    return 0


def revoke(login: str) -> int:
    if not LOGIN_RE.match(login):
        raise SystemExit("not a debug login name")
    with _engine().begin() as conn:
        _drop_login(conn, login)
    logger.info("revoked debug login %s", login)
    return 0


def list_logins() -> int:
    with _engine().begin() as conn:
        _drop_expired(conn)
        rows = conn.exec_driver_sql(
            "SELECT r.rolname, r.rolvaliduntil, shobj_description(r.oid, 'pg_authid'), "
            "(SELECT count(*) FROM pg_stat_activity a WHERE a.usename = r.rolname) "
            "FROM pg_roles r WHERE r.rolname LIKE 'dbg\\_%%' ORDER BY r.rolname"
        ).fetchall()
    if not rows:
        print("no debug logins")
    for rolname, until, comment, sessions in rows:
        print(f"{rolname}  valid until {until:%Y-%m-%d %H:%M}Z  sessions={sessions}  {comment or ''}")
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
    grant_p.add_argument("--extra", action="append", default=[], help="one more table this login may read")
    grant_p.add_argument("--reason", default="", help="why the extra table is needed")
    revoke_p = sub.add_parser("revoke", help="drop a debug login now")
    revoke_p.add_argument("login")
    sub.add_parser("list", help="show debug logins and drop the expired ones")
    args = parser.parse_args(argv)
    if args.command == "grant":
        return grant(args.hours, args.name, args.extra, args.reason)
    if args.command == "revoke":
        return revoke(args.login)
    return list_logins()


if __name__ == "__main__":
    sys.exit(main())
