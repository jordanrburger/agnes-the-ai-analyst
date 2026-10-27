import pytest

from app.auth.session_principal import DataAppViewerPrincipal
from src.audit_helpers import data_app_slug_of, with_data_app_slug


@pytest.fixture
def switch_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "data_app_query_cost" else real(name))


def _viewer(slug):
    return DataAppViewerPrincipal(
        slug=slug,
        app_id="app_1",
        owner_user_id="owner",
        owner_email="owner@example.com",
        viewer_user_id="viewer",
        viewer_email="viewer@example.com",
        intersection={},
    )


def test_both_identities_name_the_app_and_the_switch_gates_it(switch_on, monkeypatch):
    assert data_app_slug_of({"id": "u", "data_app_slug": "sales"}) == "sales"
    assert data_app_slug_of(_viewer("sales")) == "sales"
    assert data_app_slug_of({"id": "u"}) is None
    assert with_data_app_slug({"sql_preview": "x"}, {"id": "u", "data_app_slug": "sales"}) == {
        "sql_preview": "x",
        "data_app_slug": "sales",
    }

    from app import switches

    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    assert data_app_slug_of(_viewer("sales")) is None


def test_report_counts_only_this_apps_queries_per_person(seeded_app, switch_on):
    from src.data_apps import query_cost
    from src.db import get_system_db
    from src.repositories.audit import AuditRepository

    conn = get_system_db()
    audit = AuditRepository(conn)

    def log(user_id, slug, result="success", billed=0):
        audit.log(
            user_id=user_id,
            action="query.remote",
            result=result,
            params={"data_app_slug": slug, "bytes_scanned": billed, "bytes_billed": billed, "duration_ms": 1000},
        )

    tib = 1024**4
    log("alice", "sales", billed=tib)
    log("alice", "sales", billed=tib)
    log("bob", "sales", billed=tib)
    log("bob", "sales", result="error.400")
    log("alice", "other", billed=tib)
    conn.close()

    report = query_cost.build_report({"slug": "sales"}, "today")

    assert report["summary"]["queries"] == 3
    assert report["summary"]["failed"] == 1
    assert report["summary"]["bytes_billed"] == 3 * tib
    assert report["summary"]["duration_ms"] == 4000
    assert report["summary"]["spend_usd"] == round(3 * query_cost.DEFAULT_USD_PER_TIB, 4)
    assert [(p["user_id"], p["queries"]) for p in report["by_user"]] == [("alice", 2), ("bob", 1)]
    assert report["by_user"][0]["share"] == pytest.approx(2 / 3, abs=1e-4)
    assert len(report["daily"]) == 1
