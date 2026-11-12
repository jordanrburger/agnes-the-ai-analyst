from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

REPO_ROOT = Path(__file__).resolve().parents[2]


def _columns(engine, table):
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_the_four_tables_exist_with_the_shared_column_names(pg_engine_with_schema):
    engine = pg_engine_with_schema
    assert {
        "id",
        "kind",
        "title",
        "question",
        "agent_id",
        "expectations",
        "origin",
        "source_ref",
        "proposal_id",
        "item_id",
        "status",
        "runs_per_check",
        "created_by",
        "created_at",
        "updated_at",
    } <= _columns(engine, "memory_checks")
    assert {
        "id",
        "proposal_id",
        "trigger",
        "status",
        "reason",
        "runs_per_arm",
        "margin",
        "regression_check_ids",
        "baseline_rate",
        "candidate_rate",
        "cost_usd",
        "started_at",
        "finished_at",
        "attempt_count",
        "leased_by",
        "lease_expires_at",
    } <= _columns(engine, "memory_check_evaluations")
    assert {
        "id",
        "evaluation_id",
        "check_id",
        "arm",
        "role",
        "overlay",
        "verdict",
        "passes",
        "attempts",
        "detail",
        "retrieval_set",
        "attempts_detail",
        "knowledge_fingerprint",
        "model",
        "tokens_in",
        "tokens_out",
        "cost_usd",
        "created_at",
        "closed_at",
    } <= _columns(engine, "memory_check_runs")
    assert {
        "session_id",
        "run_id",
        "evaluation_id",
        "check_id",
        "arm",
        "ordinal",
        "proposal_ids",
        "status",
        "rules_fingerprint",
        "overlay_fingerprint",
        "detail",
        "cost_usd",
        "created_at",
        "finished_at",
    } <= _columns(engine, "memory_check_attempts")


def test_one_running_evaluation_per_proposal(pg_engine_with_schema):
    engine = pg_engine_with_schema
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) "
                "VALUES ('p1', 'create', 'evaluating', 's', '{}'::jsonb)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin) "
                "VALUES ('e1', 'p1', 'proposal', 'running', 3, 0.5)"
            )
        )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin) "
                "VALUES ('e2', 'p1', 'proposal', 'running', 3, 0.5)"
            )
        )


def test_a_run_is_unique_per_check_and_arm(pg_engine_with_schema):
    engine = pg_engine_with_schema
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) "
                "VALUES ('p2', 'create', 'evaluating', 's', '{}'::jsonb)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, kind, question, expectations, origin, proposal_id, status, "
                "runs_per_check) "
                "VALUES ('c1', 'question', 'q', '{}'::jsonb, 'from_proposal', 'p2', 'active', 3)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin) "
                "VALUES ('e3', 'p2', 'proposal', 'running', 3, 0.5)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_runs (id, evaluation_id, check_id, arm, role) "
                "VALUES ('r1', 'e3', 'c1', 'baseline', 'proposal')"
            )
        )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_runs (id, evaluation_id, check_id, arm, role) "
                "VALUES ('r2', 'e3', 'c1', 'baseline', 'proposal')"
            )
        )


def test_one_live_attempt_per_position(pg_engine_with_schema):
    engine = pg_engine_with_schema
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) "
                "VALUES ('p4', 'create', 'evaluating', 's', '{}'::jsonb)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, kind, question, expectations, origin, proposal_id, status, "
                "runs_per_check) "
                "VALUES ('c4', 'question', 'q', '{}'::jsonb, 'from_proposal', 'p4', 'active', 3)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin) "
                "VALUES ('e4', 'p4', 'proposal', 'running', 3, 0.5)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_runs (id, evaluation_id, check_id, arm, role) "
                "VALUES ('r4', 'e4', 'c4', 'candidate', 'proposal')"
            )
        )
        for session_id, status in (("sa", "error"), ("sb", "running")):
            conn.execute(
                sa.text(
                    "INSERT INTO memory_check_attempts "
                    "(session_id, run_id, evaluation_id, check_id, arm, ordinal, status) "
                    f"VALUES ('{session_id}', 'r4', 'e4', 'c4', 'candidate', 0, '{status}')"
                )
            )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_attempts "
                "(session_id, run_id, evaluation_id, check_id, arm, ordinal, status) "
                "VALUES ('sc', 'r4', 'e4', 'c4', 'candidate', 0, 'running')"
            )
        )


def test_arm_and_status_values_are_constrained(pg_engine_with_schema):
    with pytest.raises(sa.exc.IntegrityError), pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, kind, question, expectations, origin, status, runs_per_check) "
                "VALUES ('c9', 'question', 'q', '{}'::jsonb, 'from_proposal', 'nonsense', 3)"
            )
        )


def test_a_recheck_names_an_item_not_a_proposal_and_runs_once_per_item(pg_engine_with_schema):
    engine = pg_engine_with_schema
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) "
                "VALUES ('p5', 'create', 'applied', 's', '{}'::jsonb)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, status, current_revision, provenance) "
                "VALUES ('m5', 'active', 1, 'proposal')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, item_id, item_revision, trigger, status, runs_per_arm, "
                "margin) VALUES ('e5', 'm5', 1, 'recheck', 'running', 3, 0.5)"
            )
        )
    for values in (
        "('e6', 'p5', NULL, 'recheck')",
        "('e7', 'p5', 'm5', 'recheck')",
        "('e8', NULL, 'm5', 'proposal')",
        "('e9', NULL, 'm5', 'recheck')",
    ):
        with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_check_evaluations (id, proposal_id, item_id, trigger, status, runs_per_arm, "
                    f"margin) VALUES {values[:-1]}, 'running', 3, 0.5)"
                )
            )


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_open_unchecked_memory_proposals_become_drafted(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, "0266_metric_reference_links")
    with pg_engine.begin() as conn:
        for proposal_id, target_kind, status in (
            ("pm1", "memory", "unverified"),
            ("pm2", "memory", "applied"),
            ("ps1", "semantic_model", "unverified"),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO improvement_proposals (id, target_kind, action, status, subject, payload) "
                    "VALUES (:id, :target_kind, 'create', :status, 's', '{}'::jsonb)"
                ),
                {"id": proposal_id, "target_kind": target_kind, "status": status},
            )

    command.upgrade(cfg, "0267_memory_checks")

    with pg_engine.connect() as conn:
        statuses = dict(conn.execute(sa.text("SELECT id, status FROM improvement_proposals")).fetchall())
    assert statuses == {"pm1": "drafted", "pm2": "applied", "ps1": "unverified"}
