from unittest.mock import patch

from app.api.certified_queries import _summary
from app.api.metric_catalog_models import OwnerRef
from src.semantic.metric_approval import _owner_view


def test_metric_owner_view_carries_the_name():
    view = _owner_view({"owner_user_id": "u1", "owner_email": "a@example.com", "owner_name": "Petra Novak"})
    assert view == {"user_id": "u1", "email": "a@example.com", "name": "Petra Novak"}
    assert OwnerRef(**view).name == "Petra Novak"


def test_metric_owner_view_without_name_stays_valid():
    view = _owner_view({"owner_user_id": "u1", "owner_email": "a@example.com"})
    assert OwnerRef(**view).name is None


def test_certified_query_owner_has_name_and_email():
    query = {
        "id": "q1",
        "slug": "q",
        "title": "T",
        "question": "?",
        "parameters": [],
        "owner_user_id": "u1",
        "definition_hash": "h",
        "created_by": "u2",
        "created_at": "2026-10-01T00:00:00Z",
        "updated_at": "2026-10-02T00:00:00Z",
    }
    people = {"u1": {"email": "a@example.com", "name": "Petra Novak"}, "u2": {"email": "b@example.com", "name": "B"}}
    with patch("app.api.certified_queries.can_manage", return_value=False):
        out = _summary(query, None, people, object())
    assert out["owner"] == {"user_id": "u1", "email": "a@example.com", "name": "Petra Novak"}
    assert out["created_by_email"] == "b@example.com"
