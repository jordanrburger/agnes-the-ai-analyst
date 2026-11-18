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


def test_reading_a_held_session_as_a_super_admin_is_audited(monkeypatch):
    _held(monkeypatch, {"s1": "owner"}, reaches=True)
    logged = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kwargs: logged.append(kwargs))
    assert not visibility.denies_restricted_read({"id": "admin"}, "analyst", "s1", "admin_sessions")
    assert logged[0]["action"] == "session_analysis.restricted_read"
    assert logged[0]["resource"] == "analyst/s1"


def test_the_owner_reading_their_own_held_session_is_not_audited(monkeypatch):
    _held(monkeypatch, {"s1": "owner"}, reaches=False)
    logged = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kwargs: logged.append(kwargs))
    assert not visibility.denies_restricted_read({"id": "owner"}, "analyst", "s1", "admin_sessions")
    assert logged == []


def test_a_plain_admin_is_refused_a_held_session(monkeypatch):
    _held(monkeypatch, {"s1": "owner"}, reaches=False)
    assert visibility.denies_restricted_read({"id": "admin"}, "analyst", "s1", "admin_sessions")
    assert not visibility.denies_restricted_read({"id": "admin"}, "analyst", "s2", "admin_sessions")


def test_a_transcript_without_a_session_id_is_refused_to_a_plain_admin(monkeypatch):
    monkeypatch.setattr(visibility, "_sensitivity_on", lambda: True)
    monkeypatch.setattr(visibility, "actor_reaches_restricted", lambda actor, conn=None: False)
    assert visibility.denies_restricted_read({"id": "admin"}, "analyst", None, "test") is True
    monkeypatch.setattr(visibility, "actor_reaches_restricted", lambda actor, conn=None: True)
    assert visibility.denies_restricted_read({"id": "admin"}, "analyst", None, "test") is False


def test_a_transcript_without_a_session_id_is_open_while_scoring_is_off(monkeypatch):
    monkeypatch.setattr(visibility, "_sensitivity_on", lambda: False)
    monkeypatch.setattr(visibility, "actor_reaches_restricted", lambda actor, conn=None: False)
    assert visibility.denies_restricted_read({"id": "admin"}, "analyst", None, "test") is False


def test_restricted_sessions_stay_closed_to_admins_while_super_admin_mode_is_off(monkeypatch):
    monkeypatch.setattr(visibility, "is_super_admin_session", lambda actor, conn=None: False)
    monkeypatch.setattr(visibility, "held_back_threads", lambda source, ids: {"s1": "owner"})
    assert visibility.actor_reaches_restricted({"id": "admin"}) is False
    assert visibility.hidden_from({"id": "admin"}, "analyst", ["s1"]) == {"s1"}
    assert visibility.hidden_from({"id": "owner"}, "analyst", ["s1"]) == set()
