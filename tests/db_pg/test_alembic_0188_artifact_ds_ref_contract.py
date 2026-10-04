from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0187_artifact_form_responses"
_THIS = "0188_artifact_ds_ref_contract"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _design_system(conn, ds_id: str, slug: str, created_at: str, versions: int = 1) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO design_systems (id, slug, name, owner_user_id, created_at, updated_at) "
            "VALUES (:id, :slug, :name, 'u1', CAST(:at AS timestamptz), CAST(:at AS timestamptz))"
        ),
        {"id": ds_id, "slug": slug, "name": slug, "at": created_at},
    )
    for number in range(1, versions + 1):
        conn.execute(
            sa.text(
                "INSERT INTO design_system_versions "
                "(design_system_id, number, bundle_key, bundle_sha256, bundle_bytes, author_user_id) "
                "VALUES (:id, :n, :key, :sha, 2, 'u1')"
            ),
            {"id": ds_id, "n": number, "key": f"design-systems/{ds_id}/v{number}/bundle.json", "sha": "0" * 64},
        )


def _artifact(conn, pub_id: str, versions: list[tuple[int, str | None, str]], head: int) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
            "reader_menu, head_version, design_system_ref) "
            "VALUES (:id, :id, 'u1', 't', 'public', 'everyone', true, :head, 'stale@1')"
        ),
        {"id": pub_id, "head": head},
    )
    for number, ref, reserved_at in versions:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, "
                "design_system_ref, reserved_at) "
                "VALUES (:id, :n, 'live', 't', 'html', :key, :ref, CAST(:at AS timestamptz))"
            ),
            {
                "id": pub_id,
                "n": number,
                "key": f"artifacts/{pub_id}/v{number}/index.html",
                "ref": ref,
                "at": reserved_at,
            },
        )


def _version(conn, pub_id: str, number: int) -> tuple[str | None, str | None]:
    row = conn.execute(
        sa.text(
            "SELECT design_system_ref, design_system_ref_state FROM artifact_versions "
            "WHERE artifact_id = :id AND number = :n"
        ),
        {"id": pub_id, "n": number},
    ).one()
    return row[0], row[1]


def test_backfill_resolves_only_what_provenance_proves(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com') ON CONFLICT DO NOTHING"))
        _design_system(conn, "ds_old", "brand", "2026-01-01T00:00:00Z", versions=2)
        _design_system(conn, "ds_new", "fresh", "2026-06-01T00:00:00Z")
        _design_system(conn, "ds_kept", "kept", "2026-01-01T00:00:00Z")
        _artifact(
            conn,
            "pub1",
            [
                (1, "brand@1", "2026-02-01T00:00:00Z"),
                (2, "fresh@1", "2026-03-01T00:00:00Z"),
                (3, "brand@9", "2026-04-01T00:00:00Z"),
                (4, "ds_kept@1", "2026-04-02T00:00:00Z"),
                (5, "ds_gone@1", "2026-04-03T00:00:00Z"),
                (6, None, "2026-04-04T00:00:00Z"),
                (7, "gone@1", "2026-04-05T00:00:00Z"),
                (8, "brand@02", "2026-04-06T00:00:00Z"),
                (9, "ds_kept@01", "2026-04-07T00:00:00Z"),
                (10, " brand@1 ", "2026-04-08T00:00:00Z"),
                (11, "not a ref", "2026-04-09T00:00:00Z"),
            ],
            head=1,
        )
        _artifact(conn, "pub2", [(1, "fresh@1", "2026-03-01T00:00:00Z")], head=1)

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        assert _version(conn, "pub1", 1) == ("ds_old@1", "resolved")
        assert _version(conn, "pub1", 2) == ("fresh@1", "unresolved")
        assert _version(conn, "pub1", 3) == ("brand@9", "unresolved")
        assert _version(conn, "pub1", 4) == ("ds_kept@1", "resolved")
        assert _version(conn, "pub1", 5) == ("ds_gone@1", "unresolved")
        assert _version(conn, "pub1", 6) == (None, None)
        assert _version(conn, "pub1", 7) == ("gone@1", "unresolved")
        assert _version(conn, "pub1", 8) == ("ds_old@2", "resolved")
        assert _version(conn, "pub1", 9) == ("ds_kept@1", "resolved")
        assert _version(conn, "pub1", 10) == ("ds_old@1", "resolved")
        assert _version(conn, "pub1", 11) == ("not a ref", "unresolved")
        heads = dict(conn.execute(sa.text("SELECT id, design_system_ref FROM artifacts")).all())
    assert heads == {"pub1": "ds_old@1", "pub2": "fresh@1"}


def test_downgrade_drops_the_state_column(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)
    columns = {c["name"] for c in sa.inspect(pg_engine).get_columns("artifact_versions")}
    assert "design_system_ref_state" not in columns
    command.upgrade(cfg, _THIS)
