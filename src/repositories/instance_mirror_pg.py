from __future__ import annotations

import functools
import json
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.context import every_test_run
from src.instance_mirror.entities import MARKED_TABLES, MARKER, ROOTS, Child, Root
from src.sql_ident import quote_ident

_JSON_TYPES = frozenset({"json", "jsonb"})
_RUN_HISTORY = 50


def _every_run(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with every_test_run():
            return method(*args, **kwargs)

    return wrapper


def _wire_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (list, tuple)):
        return [_wire_value(v) for v in value]
    return value


def _wire_row(row: Mapping[Any, Any]) -> dict[str, Any]:
    return {str(key): _wire_value(value) for key, value in row.items()}


def _cols(alias: str, columns: Iterable[str]) -> str:
    return ", ".join(f"{alias}.{quote_ident(column)}" for column in columns)


def _key_text(alias: str, key: Sequence[str]) -> list[str]:
    return [f"cast({alias}.{quote_ident(column)} as text)" for column in key]


def _joined(source: str) -> str:
    return f"({source})" if " join " in source else source


def _tagged(alias: str, tagged: bool) -> str:
    return f" and {alias}.test_run_id is null" if tagged else ""


def _window(root: Root, since: str | None, where: list[str], params: dict[str, Any]) -> None:
    if since and root.window:
        where.append(root.window)
        params["mirror_since"] = since


class InstanceMirrorPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._types: dict[str, dict[str, str]] = {}

    def eligible_count(self, root: Root, *, strict: bool) -> int:
        settled = f" and {root.settled}" if root.settled else ""
        sql = f"select count(*) from {root.source} where {root.keep}{settled}"
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text(sql), {"mirror_strict": strict}).scalar() or 0)

    def export_roots(
        self,
        root: Root,
        after_at: str | None,
        after_key: str | None,
        limit: int,
        *,
        strict: bool,
        ids: Sequence[str] | None = None,
        since: str | None = None,
    ) -> list[dict[str, Any]]:
        where = [root.keep]
        if root.settled:
            where.append(root.settled)
        params: dict[str, Any] = {"limit": limit, "mirror_strict": strict}
        _window(root, since, where, params)
        if ids is not None:
            where.append(f"cast(t.{quote_ident(root.key)} as text) = any(:ids)")
            params["ids"] = list(ids)
        if after_at is not None:
            where.append(
                f"({root.cursor}, cast(t.{quote_ident(root.key)} as text)) > (cast(:after_at as timestamptz), :after_key)"
            )
            params.update(after_at=after_at, after_key=after_key or "")
        sql = (
            f"select {_cols('t', root.columns)}, {root.cursor} as _mirror_cursor from {root.source} "
            f"where {' and '.join(where)} order by {root.cursor}, cast(t.{quote_ident(root.key)} as text) limit :limit"
        )
        with self._engine.connect() as conn:
            return [_wire_row(row) for row in conn.execute(sa.text(sql), params).mappings()]

    def export_children(
        self,
        root: Root,
        child: Child,
        root_ids: Sequence[str],
        after: Sequence[str] | None,
        limit: int,
        *,
        strict: bool,
        since: str | None = None,
    ) -> list[dict[str, Any]]:
        order = [f"cast(t.{quote_ident(root.key)} as text)", *_key_text("c", child.key)]
        where = [root.keep, f"t.{quote_ident(root.key)} = any(:ids)"]
        if root.settled:
            where.append(root.settled)
        if child.where:
            where.append(child.where)
        params: dict[str, Any] = {"ids": list(root_ids), "limit": limit, "mirror_strict": strict}
        _window(root, since, where, params)
        if after:
            if len(after) != len(order):
                raise ValueError("cursor does not match the entity key")
            names = [f":k{index}" for index in range(len(order))]
            where.append(f"({', '.join(order)}) > ({', '.join(names)})")
            params.update({f"k{index}": str(value) for index, value in enumerate(after)})
        sql = (
            f"select {_cols('c', child.columns)}, {', '.join(f'{expr} as _mirror_k{index}' for index, expr in enumerate(order))} "
            f"from {quote_ident(child.table)} c join {_joined(root.source)} on {child.join} "
            f"where {' and '.join(where)}{_tagged('c', child.tagged)} order by {', '.join(order)} limit :limit"
        )
        with self._engine.connect() as conn:
            return [_wire_row(row) for row in conn.execute(sa.text(sql), params).mappings()]

    def eligible_ids(
        self, root: Root, after: str | None, limit: int, *, strict: bool, since: str | None = None
    ) -> list[str]:
        table = root.source.split(" ", 1)[0]
        key = f"cast(t.{quote_ident(root.key)} as text)"
        where = [root.keep]
        params: dict[str, Any] = {"limit": limit, "mirror_strict": strict}
        _window(root, since, where, params)
        if after:
            where.append(f"{key} > :after")
            params["after"] = after
        sql = f"select {key} as id from {quote_ident(table)} t where {' and '.join(where)} order by {key} limit :limit"
        with self._engine.connect() as conn:
            return [str(row.id) for row in conn.execute(sa.text(sql), params)]

    def users_by_ids(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        return self._lookup("select id, email, name, kind from users where id = any(:ids)", ids, "id")

    def users_by_emails(self, emails: Iterable[str]) -> dict[str, dict[str, Any]]:
        wanted = sorted({str(email).strip().lower() for email in emails if email})
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select distinct on (lower(email)) id, email, name, kind, lower(email) as folded from users "
                    "where lower(email) = any(:emails) order by lower(email), created_at, id"
                ),
                {"emails": wanted},
            ).mappings()
            return {row["folded"]: dict(row) for row in rows}

    def groups_by_ids(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        return self._lookup("select id, name, description from user_groups where id = any(:ids)", ids, "id")

    def agents_by_ids(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        return self._lookup(
            "select a.id, a.slug, a.name, a.owner_user_id, u.email as owner_email, u.name as owner_name, "
            "u.kind as owner_kind from agents a join users u on u.id = a.owner_user_id where a.id = any(:ids)",
            ids,
            "id",
        )

    def domains_by_ids(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        return self._lookup(
            "select id, slug, name, description, icon, color, status from memory_domains where id = any(:ids)",
            ids,
            "id",
        )

    def identities_by_ids(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        return self._lookup(
            "select i.id, i.kind, i.value, i.first_seen_at, i.last_seen_at, i.user_id from client_identities i "
            "where i.id = any(:ids)",
            ids,
            "id",
        )

    def _lookup(self, sql: str, ids: Iterable[str], key: str) -> dict[str, dict[str, Any]]:
        wanted = sorted({str(value) for value in ids if value})
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            return {str(row[key]): dict(row) for row in conn.execute(sa.text(sql), {"ids": wanted}).mappings()}

    def agent_id(self, owner_user_id: str, slug: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "select id from agents where owner_user_id = :owner and slug = :slug and deleted_at is null "
                    "order by created_at limit 1"
                ),
                {"owner": owner_user_id, "slug": slug},
            ).scalar()
        return str(value) if value else None

    def identity_id(self, kind: str, value: str, user_id: str | None, first_seen_at: str | None) -> str:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into client_identities (id, kind, value, user_id, first_seen_at, last_seen_at) "
                    "values (:id, :kind, :value, :user_id, coalesce(cast(:seen as timestamptz), now()), "
                    "coalesce(cast(:seen as timestamptz), now())) on conflict (kind, value) do nothing"
                ),
                {
                    "id": "cid_" + uuid.uuid4().hex,
                    "kind": kind,
                    "value": value,
                    "user_id": user_id,
                    "seen": first_seen_at,
                },
            )
            return str(
                conn.execute(
                    sa.text("select id from client_identities where kind = :kind and value = :value"),
                    {"kind": kind, "value": value},
                ).scalar()
            )

    def column_types(self, table: str) -> dict[str, str]:
        cached = self._types.get(table)
        if cached is not None:
            return cached
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select a.attname as name, format_type(a.atttypid, a.atttypmod) as type from pg_attribute a "
                    "where a.attrelid = to_regclass(:table) and a.attnum > 0 and not a.attisdropped"
                ),
                {"table": table},
            )
            types = {row.name: row.type for row in rows}
        self._types[table] = types
        return types

    def _insert_sql(
        self, table: str, columns: Sequence[str], key: Sequence[str] | None, update_only_marked: bool
    ) -> sa.TextClause:
        types = self.column_types(table)
        missing = [column for column in columns if column not in types]
        if missing:
            raise ValueError(f"{table} has no column {missing[0]!r}")
        names = ", ".join(quote_ident(column) for column in columns)
        values = ", ".join(f"cast(:p{index} as {types[column]})" for index, column in enumerate(columns))
        sql = f"insert into {quote_ident(table)} ({names}) values ({values})"
        if key:
            updates = [column for column in columns if column not in key]
            if updates:
                assignments = ", ".join(f"{quote_ident(column)} = excluded.{quote_ident(column)}" for column in updates)
                guard = f" where {quote_ident(table)}.{MARKER} is not null" if update_only_marked else ""
                sql += f" on conflict ({', '.join(quote_ident(column) for column in key)}) do update set {assignments}{guard}"
            else:
                sql += f" on conflict ({', '.join(quote_ident(column) for column in key)}) do nothing"
        return sa.text(sql)

    def _params(self, table: str, columns: Sequence[str], row: Mapping[str, Any]) -> dict[str, Any]:
        types = self.column_types(table)
        params: dict[str, Any] = {}
        for index, column in enumerate(columns):
            value = row.get(column)
            if value is not None and types[column] in _JSON_TYPES:
                value = json.dumps(value)
            params[f"p{index}"] = value
        return params

    def _write(
        self,
        conn: Connection,
        statement: sa.TextClause,
        table: str,
        columns: Sequence[str],
        rows: Sequence[Mapping[str, Any]],
    ) -> tuple[int, int]:
        if not rows:
            return 0, 0
        batch = [self._params(table, columns, row) for row in rows]
        try:
            with conn.begin_nested():
                conn.execute(statement, batch)
            return len(batch), 0
        except sa.exc.IntegrityError:
            pass
        written = refused = 0
        for params in batch:
            try:
                with conn.begin_nested():
                    conn.execute(statement, params)
                written += 1
            except sa.exc.IntegrityError:
                refused += 1
        return written, refused

    @_every_run
    def write_page(
        self,
        root: Root,
        roots: Sequence[Mapping[str, Any]],
        children: Mapping[str, Sequence[Mapping[str, Any]]],
        source_id: str,
    ) -> dict[str, Any]:
        report: dict[str, Any] = {"written": 0, "refused": 0, "children": {}}
        columns = (*root.columns, MARKER)
        statement = self._insert_sql(root.table, columns, (root.key,), True)
        with self._engine.begin() as conn:
            written, refused = self._write(
                conn, statement, root.table, columns, [{**row, MARKER: source_id} for row in roots]
            )
            report.update(written=written, refused=refused)
            ids = [str(row[root.key]) for row in roots]
            owned = self._marked(conn, root, ids)
            for child in root.children:
                rows = [row for row in children.get(child.name, ()) if str(row.get("_mirror_root")) in owned]
                self._delete_children(conn, root, child, sorted(owned))
                child_columns = tuple(c for c in child.columns if not (child.generated_key and c in child.key))
                if child.marked:
                    child_columns = (*child_columns, MARKER)
                    rows = [{**row, MARKER: source_id} for row in rows]
                child_statement = self._insert_sql(
                    child.table, child_columns, None if child.generated_key else child.key, False
                )
                done, skipped = self._write(conn, child_statement, child.table, child_columns, rows)
                report["children"][child.name] = {"written": done, "refused": skipped}
        return report

    def _marked(self, conn: Connection, root: Root, ids: Sequence[str]) -> set[str]:
        if not ids:
            return set()
        rows = conn.execute(
            sa.text(
                f"select cast({quote_ident(root.key)} as text) as id from {quote_ident(root.table)} "
                f"where cast({quote_ident(root.key)} as text) = any(:ids) and {MARKER} is not null"
            ),
            {"ids": list(ids)},
        )
        return {str(row.id) for row in rows}

    def _delete_children(self, conn: Connection, root: Root, child: Child, ids: Sequence[str]) -> int:
        if not ids:
            return 0
        result = conn.execute(
            sa.text(
                f"delete from {quote_ident(child.table)} c using {quote_ident(root.table)} t "
                f"where {child.join} and cast(t.{quote_ident(root.key)} as text) = any(:ids)"
            ),
            {"ids": list(ids)},
        )
        return int(result.rowcount or 0)

    @_every_run
    def marked_ids(self, root: Root, after: str | None, limit: int) -> list[str]:
        key = f"cast({quote_ident(root.key)} as text)"
        where = f"{MARKER} is not null" + (f" and {key} > :after" if after else "")
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"select {key} as id from {quote_ident(root.table)} where {where} order by {key} limit :limit"),
                {"after": after, "limit": limit},
            )
            return [str(row.id) for row in rows]

    @_every_run
    def delete_roots(self, root: Root, ids: Sequence[str]) -> int:
        if not ids:
            return 0
        with self._engine.begin() as conn:
            marked = sorted(self._marked(conn, root, ids))
            if root.table == "client_sessions" and marked:
                from src.repositories.client_sessions_pg import _delete_projection

                keys = conn.execute(
                    sa.text("select legacy_key from client_sessions where id = any(:ids)"), {"ids": marked}
                ).scalars()
                _delete_projection(conn, [str(key) for key in keys if key])
            for child in reversed(root.children):
                self._delete_children(conn, root, child, marked)
            result = conn.execute(
                sa.text(
                    f"delete from {quote_ident(root.table)} where cast({quote_ident(root.key)} as text) = any(:ids) "
                    f"and {MARKER} is not null"
                ),
                {"ids": marked},
            )
            return int(result.rowcount or 0)

    @_every_run
    def marked_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        with self._engine.connect() as conn:
            for table in MARKED_TABLES:
                counts[table] = int(
                    conn.execute(
                        sa.text(f"select count(*) from {quote_ident(table)} where {MARKER} is not null")
                    ).scalar()
                    or 0
                )
        return counts

    @_every_run
    def reset(self) -> dict[str, int]:
        deleted: dict[str, int] = {}
        for root in reversed(ROOTS):
            total = 0
            while True:
                ids = self.marked_ids(root, None, 500)
                if not ids:
                    break
                total += self.delete_roots(root, ids)
            deleted[root.name] = total
        with self._engine.begin() as conn:
            conn.execute(sa.text("delete from instance_mirror_cursors"))
        return deleted

    def cursor(self, entity: str) -> tuple[str | None, str | None]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("select cursor_at, cursor_key from instance_mirror_cursors where entity = :entity"),
                {"entity": entity},
            ).first()
        if row is None or row.cursor_at is None:
            return None, None
        key = row.cursor_key
        return _wire_value(row.cursor_at), str(key[0]) if isinstance(key, list) and key else None

    def cursors(self) -> dict[str, dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("select entity, cursor_at, cursor_key, updated_at from instance_mirror_cursors")
            ).mappings()
            return {row["entity"]: _wire_row({k: v for k, v in row.items() if k != "entity"}) for row in rows}

    def set_cursor(self, entity: str, cursor_at: str, cursor_key: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into instance_mirror_cursors (entity, cursor_at, cursor_key, updated_at) "
                    "values (:entity, cast(:at as timestamptz), cast(:key as jsonb), now()) on conflict (entity) "
                    "do update set cursor_at = excluded.cursor_at, cursor_key = excluded.cursor_key, updated_at = now()"
                ),
                {"entity": entity, "at": cursor_at, "key": json.dumps([cursor_key])},
            )

    def person(self, source_user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "select m.source_user_id, m.user_id, m.email, m.created from instance_mirror_people m "
                        "join users u on u.id = m.user_id where m.source_user_id = :id"
                    ),
                    {"id": source_user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def map_person(self, source_user_id: str, user_id: str, email: str, created: bool) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into instance_mirror_people (source_user_id, user_id, email, created, mapped_at) "
                    "values (:source, :user, :email, :created, now()) on conflict (source_user_id) do update set "
                    "user_id = excluded.user_id, email = excluded.email, "
                    "created = instance_mirror_people.created or excluded.created, mapped_at = now()"
                ),
                {"source": source_user_id, "user": user_id, "email": email, "created": created},
            )

    def people_counts(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "select count(*) as mapped, count(*) filter (where created) as created from instance_mirror_people"
                )
            ).first()
        return (
            {"mapped": int(row.mapped or 0), "created": int(row.created or 0)} if row else {"mapped": 0, "created": 0}
        )

    def start_run(self, kind: str, trigger: str) -> str:
        run_id = "imr_" + uuid.uuid4().hex
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into instance_mirror_runs (id, kind, trigger, status, started_at) "
                    "values (:id, :kind, :trigger, 'running', now())"
                ),
                {"id": run_id, "kind": kind, "trigger": trigger},
            )
        return run_id

    def finish_run(self, run_id: str, status: str, report: Mapping[str, Any], error: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "update instance_mirror_runs set status = :status, finished_at = now(), "
                    "report = cast(:report as jsonb), error = :error where id = :id"
                ),
                {"id": run_id, "status": status, "report": json.dumps(report, default=str), "error": error},
            )
            conn.execute(
                sa.text(
                    "delete from instance_mirror_runs where id in (select id from instance_mirror_runs "
                    "order by started_at desc offset :keep)"
                ),
                {"keep": _RUN_HISTORY},
            )

    def runs(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select id, kind, trigger, status, started_at, finished_at, report, error from instance_mirror_runs "
                    "order by started_at desc limit :limit"
                ),
                {"limit": limit},
            ).mappings()
            return [_wire_row(row) for row in rows]

    def last_finished(self, kind: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "select max(finished_at) from instance_mirror_runs where kind = :kind and status = 'succeeded'"
                ),
                {"kind": kind},
            ).scalar()
        return _wire_value(value) if value else None

    def release_sample(self, pairs: Sequence[tuple[str, str]], released_by: str | None) -> int:
        if not pairs:
            return 0
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "insert into instance_mirror_samples (source, thread_id, released_at, released_by) "
                    "values (:source, :thread_id, now(), :by) on conflict (source, thread_id) do nothing"
                ),
                [{"source": source, "thread_id": thread_id, "by": released_by} for source, thread_id in pairs],
            )
        return len(pairs)

    def clear_sample(self) -> int:
        with self._engine.begin() as conn:
            return int(conn.execute(sa.text("delete from instance_mirror_samples")).rowcount or 0)

    def sample_size(self) -> int:
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text("select count(*) from instance_mirror_samples")).scalar() or 0)

    @_every_run
    def held_copy(self, source: str, thread_id: str) -> bool:
        if source == "chat":
            sql = "select 1 from chat_sessions t where t.id = :thread and t.mirrored_from is not null"
        elif source == "analyst":
            sql = (
                "select 1 from client_sessions t where (t.id = :thread or t.client_session_id = :thread) "
                "and t.mirrored_from is not null"
            )
        else:
            sql = (
                "select 1 from session_facets t where t.source = :source and t.thread_id = :thread "
                "and t.mirrored_from is not null and t.test_run_id is null"
            )
        sql += (
            " and not exists (select 1 from instance_mirror_samples ims where ims.source = :source "
            "and ims.thread_id = :thread)"
        )
        with self._engine.connect() as conn:
            return conn.execute(sa.text(sql + " limit 1"), {"source": source, "thread": thread_id}).first() is not None

    def own_threads(self, threads: Sequence[str]) -> set[str]:
        pairs = [thread.split("/", 1) for thread in threads if "/" in thread]
        if not pairs:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select distinct ms.source || '/' || ms.thread_id as thread from memory_signals ms "
                    "join unnest(cast(:sources as text[]), cast(:threads as text[])) as k(source, thread_id) "
                    "on k.source = ms.source and k.thread_id = ms.thread_id "
                    "where ms.test_run_id is null and (ms.mirrored_from is null or exists (select 1 from "
                    "instance_mirror_samples ims where ims.source = ms.source and ims.thread_id = ms.thread_id))"
                ),
                {"sources": [p[0] for p in pairs], "threads": [p[1] for p in pairs]},
            )
            return {str(row.thread) for row in rows}

    @_every_run
    def copied_ids(self, table: str, ids: Sequence[str]) -> set[str]:
        if table not in MARKED_TABLES or not ids:
            return set()
        key = "question_key" if table in ("memory_open_questions", "memory_open_question_groups") else "id"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"select cast({key} as text) as id from {quote_ident(table)} "
                    f"where cast({key} as text) = any(:ids) and {MARKER} is not null"
                ),
                {"ids": [str(value) for value in ids]},
            )
            return {str(row.id) for row in rows}

    def eligible_child_ids(
        self, root: Root, child: Child, root_ids: Sequence[str], *, strict: bool, since: str | None = None
    ) -> list[tuple[str, str]]:
        if len(child.key) != 1 or not root_ids:
            return []
        where = [root.keep, f"t.{quote_ident(root.key)} = any(:ids)"]
        params: dict[str, Any] = {"ids": list(root_ids), "mirror_strict": strict}
        if child.where:
            where.append(child.where)
        _window(root, since, where, params)
        sql = (
            f"select cast(t.{quote_ident(root.key)} as text) as root, cast(c.{quote_ident(child.key[0])} as text) as id "
            f"from {quote_ident(child.table)} c join {_joined(root.source)} on {child.join} "
            f"where {' and '.join(where)}{_tagged('c', child.tagged)}"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params)
            return [(str(row.root), str(row.id)) for row in rows]

    @_every_run
    def delete_children_except(self, root: Root, child: Child, root_ids: Sequence[str], keep: Sequence[str]) -> int:
        if len(child.key) != 1 or not root_ids:
            return 0
        with self._engine.begin() as conn:
            marked = sorted(self._marked(conn, root, root_ids))
            if not marked:
                return 0
            result = conn.execute(
                sa.text(
                    f"delete from {quote_ident(child.table)} c using {quote_ident(root.table)} t "
                    f"where {child.join} and cast(t.{quote_ident(root.key)} as text) = any(:ids) "
                    f"and cast(c.{quote_ident(child.key[0])} as text) <> all(:keep)"
                ),
                {"ids": marked, "keep": list(keep)},
            )
            return int(result.rowcount or 0)

    @contextmanager
    def run_lock(self, name: str) -> Iterator[bool]:
        with self._engine.connect() as conn:
            held = bool(conn.execute(sa.text("select pg_try_advisory_lock(hashtext(:key))"), {"key": name}).scalar())
            conn.commit()
            try:
                yield held
            finally:
                if held:
                    conn.execute(sa.text("select pg_advisory_unlock(hashtext(:key))"), {"key": name})
                    conn.commit()

    @_every_run
    def child_ids(self, root: Root, child: Child, root_ids: Sequence[str]) -> set[str]:
        if len(child.key) != 1 or not root_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"select cast(c.{quote_ident(child.key[0])} as text) as id from {quote_ident(child.table)} c "
                    f"join {quote_ident(root.table)} t on {child.join} "
                    f"where cast(t.{quote_ident(root.key)} as text) = any(:ids) and t.{MARKER} is not null"
                ),
                {"ids": list(root_ids)},
            )
            return {str(row.id) for row in rows}
