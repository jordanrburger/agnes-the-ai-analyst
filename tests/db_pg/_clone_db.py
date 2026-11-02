from __future__ import annotations

import itertools
import os
from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa

from src.sql_ident import quote_ident
from tests.db_pg import _schema_replay as sr

_counter = itertools.count(1)


class _State:
    admin: sa.Engine | None = None
    template: str | None = None
    clone: sa.Engine | None = None
    clone_kind: str | None = None
    node: object | None = None


S = _State()


def _admin(base: sa.Engine) -> sa.Engine:
    if S.admin is None:
        S.admin = sa.create_engine(base.url, isolation_level="AUTOCOMMIT", poolclass=sa.pool.NullPool)
    return S.admin


def _ddl(base: sa.Engine, sql: str) -> None:
    with _admin(base).connect() as conn:
        conn.execute(sa.text(sql))


def _ensure_template(base: sa.Engine) -> str:
    if S.template is not None:
        return S.template
    name = f"{base.url.database}_tmpl"
    _ddl(base, f"DROP DATABASE IF EXISTS {quote_ident(name)} WITH (FORCE)")
    _ddl(base, f"CREATE DATABASE {quote_ident(name)}")
    template = sa.create_engine(base.url.set(database=name), poolclass=sa.pool.NullPool)
    try:
        sr.reset_to_head(template)
        sr.reset_to_head(template)
    finally:
        template.dispose()
    _ddl(base, f"ALTER DATABASE {quote_ident(name)} ALLOW_CONNECTIONS false")
    S.template = name
    return name


def _server_version_num(base: sa.Engine) -> int:
    with _admin(base).connect() as conn:
        return int(conn.execute(sa.text("SHOW server_version_num")).scalar_one())


def _create(base: sa.Engine, name: str, kind: str) -> None:
    source = _ensure_template(base) if kind == "head" else "template1"
    strategy = " STRATEGY FILE_COPY" if _server_version_num(base) >= 150000 else ""
    _ddl(base, f"CREATE DATABASE {quote_ident(name)} TEMPLATE {quote_ident(source)}{strategy}")


def _drop_app_engines() -> None:
    from src import db_pg

    db_pg.dispose()


@contextmanager
def _without_item_timeout(item) -> Iterator[None]:
    from pytest_timeout import _get_item_settings

    settings = _get_item_settings(item)
    armed = bool(settings.timeout) and settings.timeout > 0 and not settings.func_only
    hooks = item.config.pluginmanager.hook
    if armed:
        hooks.pytest_timeout_cancel_timer(item=item)
    try:
        yield
    finally:
        if armed:
            hooks.pytest_timeout_set_timer(item=item, settings=settings)


@contextmanager
def outside_item_timeout() -> Iterator[None]:
    if S.node is None:
        yield
        return
    with _without_item_timeout(S.node):
        yield


def engine_for(request, base: sa.Engine, *, head: bool) -> sa.Engine:
    if head and S.template is None:
        with _without_item_timeout(request.node):
            _ensure_template(base)
    if S.clone is None:
        name = f"{base.url.database}_{os.getpid()}_c{next(_counter)}"
        kind = "head" if head else "empty"
        request.addfinalizer(_teardown)
        _create(base, name, kind)
        S.clone = sa.create_engine(base.url.set(database=name), future=True)
        S.clone_kind = kind
        _drop_app_engines()
        sr._forget_snapshots_keyed_on_database_state()
    elif head and S.clone_kind == "empty" and not promote_to_head(S.clone):
        sr.reset_to_head(S.clone)
        S.clone_kind = "head"
    return S.clone


def promote_to_head(engine: sa.Engine) -> bool:
    if S.clone is None or engine is not S.clone or S.clone_kind != "empty":
        return False
    if not sr._public_is_empty(S.clone):
        return False
    name = S.clone.url.database
    if S.template is None:
        with outside_item_timeout():
            _ensure_template(S.clone)
    S.clone.dispose()
    _drop_app_engines()
    _ddl(S.clone, f"DROP DATABASE {quote_ident(name)} WITH (FORCE)")
    _create(S.clone, name, "head")
    S.clone_kind = "head"
    sr._forget_snapshots_keyed_on_database_state()
    return True


def _teardown() -> None:
    engine, S.clone, S.clone_kind = S.clone, None, None
    if engine is None:
        return
    engine.dispose()
    _drop_app_engines()
    if S.admin is not None:
        with S.admin.connect() as conn:
            conn.execute(sa.text(f"DROP DATABASE IF EXISTS {quote_ident(engine.url.database)} WITH (FORCE)"))
