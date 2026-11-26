from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_SIGNAL_COLUMNS = "app_id, signal_id, kind, severity, title, body, tab_id, created_at, updated_at, resolved_at"
_FIELDS = ("kind", "severity", "title", "body", "tab_id")


class DataAppSignalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def list_signals(self, app_id: str, *, open_only: bool = True) -> list[dict[str, Any]]:
        where = " AND resolved_at IS NULL" if open_only else ""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_SIGNAL_COLUMNS} FROM data_app_signals WHERE app_id = :a{where} "
                    "ORDER BY created_at, signal_id"
                ),
                {"a": app_id},
            ).mappings()
            return [dict(row) for row in rows]

    def replace_snapshot(
        self, app_id: str, signals: list[dict[str, Any]], *, via: str = "publish"
    ) -> dict[str, list[dict[str, Any]]]:
        added: list[dict[str, Any]] = []
        changed: list[dict[str, Any]] = []
        resolved: list[dict[str, Any]] = []
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"data_app_signals:{app_id}"})
            existing = {
                row["signal_id"]: dict(row)
                for row in conn.execute(
                    sa.text(f"SELECT {_SIGNAL_COLUMNS} FROM data_app_signals WHERE app_id = :a FOR UPDATE"),
                    {"a": app_id},
                ).mappings()
            }
            seen: set[str] = set()
            for signal in signals:
                seen.add(signal["signal_id"])
                params = {"a": app_id, **{k: signal.get(k) for k in ("signal_id", *_FIELDS)}}
                before = existing.get(signal["signal_id"])
                if before is None:
                    conn.execute(
                        sa.text(
                            "INSERT INTO data_app_signals (app_id, signal_id, kind, severity, title, body, tab_id) "
                            "VALUES (:a, :signal_id, :kind, :severity, :title, :body, :tab_id)"
                        ),
                        params,
                    )
                    added.append(signal)
                    continue
                if before["resolved_at"] is None and all(before[k] == signal.get(k) for k in _FIELDS):
                    continue
                conn.execute(
                    sa.text(
                        "UPDATE data_app_signals SET kind = :kind, severity = :severity, title = :title, "
                        "body = :body, tab_id = :tab_id, updated_at = now(), resolved_at = NULL "
                        "WHERE app_id = :a AND signal_id = :signal_id"
                    ),
                    params,
                )
                (added if before["resolved_at"] is not None else changed).append(signal)
            for signal_id, before in existing.items():
                if signal_id in seen or before["resolved_at"] is not None:
                    continue
                conn.execute(
                    sa.text(
                        "UPDATE data_app_signals SET resolved_at = now(), updated_at = now() "
                        "WHERE app_id = :a AND signal_id = :s"
                    ),
                    {"a": app_id, "s": signal_id},
                )
                resolved.append(before)
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_signal_reports (app_id, via) VALUES (:a, :v) "
                    "ON CONFLICT (app_id) DO UPDATE SET reported_at = now(), via = EXCLUDED.via"
                ),
                {"a": app_id, "v": via},
            )
        return {"added": added, "changed": changed, "resolved": resolved}

    def last_reported(self, app_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT reported_at, via FROM data_app_signal_reports WHERE app_id = :a"),
                    {"a": app_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def get_follow(self, user_id: str, app_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT user_id, app_id, kinds, updated_at FROM data_app_signal_follows "
                        "WHERE user_id = :u AND app_id = :a"
                    ),
                    {"u": user_id, "a": app_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def set_follow(self, user_id: str, app_id: str, kinds: list[str] | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_signal_follows (user_id, app_id, kinds) "
                    "VALUES (:u, :a, CAST(:k AS jsonb)) "
                    "ON CONFLICT (user_id, app_id) DO UPDATE SET kinds = EXCLUDED.kinds, updated_at = now()"
                ),
                {"u": user_id, "a": app_id, "k": None if kinds is None else json.dumps(kinds)},
            )

    def list_follows(self, app_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT user_id, app_id, kinds FROM data_app_signal_follows WHERE app_id = :a"),
                {"a": app_id},
            ).mappings()
            return [dict(row) for row in rows]

    def delete_for_app(self, app_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM data_app_signals WHERE app_id = :a"), {"a": app_id})
            conn.execute(sa.text("DELETE FROM data_app_signal_follows WHERE app_id = :a"), {"a": app_id})
            conn.execute(sa.text("DELETE FROM data_app_signal_reports WHERE app_id = :a"), {"a": app_id})
