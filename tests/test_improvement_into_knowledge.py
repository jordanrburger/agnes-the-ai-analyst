import pytest
from starlette.requests import Request

from app.web import spa


def _request(path: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []})


@pytest.fixture
def knowledge(monkeypatch):
    def apply(on: bool, admin: bool, metric_owner: bool):
        monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: on)
        monkeypatch.setattr("app.auth.access.is_admin_session", lambda user: admin)
        monkeypatch.setattr("src.corporate_memory.curation.metric_owner_scope", lambda user: metric_owner)

    return apply


def test_a_memory_curator_reviews_in_knowledge(knowledge):
    knowledge(True, False, False)
    assert spa._improvement_into_knowledge_redirect(_request("/admin/improvement"), {"id": "u1"}) == "/knowledge/memory"


@pytest.mark.parametrize(
    ("on", "admin", "metric_owner"),
    [(False, False, False), (True, True, False), (True, False, True)],
)
def test_improvement_stays_for_admins_metric_owners_and_when_off(knowledge, on, admin, metric_owner):
    knowledge(on, admin, metric_owner)
    assert spa._improvement_into_knowledge_redirect(_request("/admin/improvement"), {"id": "u1"}) is None
