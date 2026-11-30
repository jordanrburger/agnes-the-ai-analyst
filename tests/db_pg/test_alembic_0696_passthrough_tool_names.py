from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _insert_tool(conn, tool_id: str, exposed_name: str, *, read_only: bool = False) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO tool_registry (tool_id, source_id, original_name, exposed_name, mode, mutating, "
            "admin_read_only) VALUES (:tool_id, 'src_coa', :original, :exposed, 'passthrough', :mutating, :marked)"
        ),
        {
            "tool_id": tool_id,
            "original": exposed_name.rsplit(".", 1)[-1],
            "exposed": exposed_name,
            "mutating": not read_only,
            "marked": True if read_only else None,
        },
    )


def test_0696_renames_dotted_names_so_a_marked_tool_matches_the_name_chat_calls(pg_engine, monkeypatch):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, "0695_absences_view_one_account")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO mcp_sources (id, name, transport, command) "
                "VALUES ('src_coa', 'fi_chart_of_accounts', 'stdio', 'coa-mcp')"
            )
        )
        _insert_tool(conn, "src_coa.fi_chart_of_accounts.coa_chart", "fi_chart_of_accounts.coa_chart", read_only=True)
        _insert_tool(conn, "src_coa.taken", "fi_chart_of_accounts_coa_submit")
        _insert_tool(conn, "src_coa.fi_chart_of_accounts.coa_submit", "fi_chart_of_accounts.coa_submit")
        _insert_tool(conn, "src_coa.plain", "coa_status")

    command.upgrade(cfg, "0696_passthrough_tool_names")

    with pg_engine.connect() as conn:
        names = dict(conn.execute(sa.text("SELECT tool_id, exposed_name FROM tool_registry")).all())
    assert names == {
        "src_coa.fi_chart_of_accounts.coa_chart": "fi_chart_of_accounts_coa_chart",
        "src_coa.taken": "fi_chart_of_accounts_coa_submit",
        "src_coa.fi_chart_of_accounts.coa_submit": "fi_chart_of_accounts_coa_submit_2",
        "src_coa.plain": "coa_status",
    }

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    from app.chat import tool_approvals

    index = tool_approvals._passthrough_index()
    assert (
        tool_approvals._read_only_match("mcp__agnes-foundation__fi_chart_of_accounts_coa_chart", index)
        == "src_coa.fi_chart_of_accounts.coa_chart"
    )
