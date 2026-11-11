from app.auth import session_sensitivity as visibility


def _held(monkeypatch, held, reaches):
    monkeypatch.setattr(
        visibility, "held_back_threads", lambda source, ids: {k: v for k, v in held.items() if k in ids}
    )
    monkeypatch.setattr(visibility, "actor_reaches_restricted", lambda actor, conn=None: reaches)


def test_restricted_session_is_hidden_from_a_plain_admin(monkeypatch):
    _held(monkeypatch, {"s1": "owner"}, reaches=False)
    assert visibility.hidden_from({"id": "admin"}, "analyst", ["s1", "s2"]) == {"s1"}


def test_owner_and_super_admin_still_read_it(monkeypatch):
    _held(monkeypatch, {"s1": "owner"}, reaches=False)
    assert visibility.hidden_from({"id": "owner"}, "analyst", ["s1"]) == set()
    _held(monkeypatch, {"s1": "owner"}, reaches=True)
    assert visibility.hidden_from({"id": "admin"}, "analyst", ["s1"]) == set()


def test_unowned_restricted_session_has_no_owner_exception(monkeypatch):
    _held(monkeypatch, {"s1": None}, reaches=False)
    assert visibility.is_hidden_from({"id": ""}, "analyst", "s1")
