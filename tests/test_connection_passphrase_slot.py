"""#2438: ``PUT/DELETE /api/admin/source-connections/{id}/secret?kind=passphrase``
— the third per-connection vault slot, holding a Snowflake key-pair private
key's passphrase.

Why a slot at all (and not the instance-global datasource secret it replaces)
is argued in ``tests/test_snowflake_passphrase_per_connection.py``, which
covers the resolver half. This file covers the HTTP contract: who may write
one, where it lands, and — the part with real blast radius — that a
``passphrase`` write or clear does NOT touch the storage-token machinery that
both branches used to key on ``kind != "master"``.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests

BASE = "/api/admin/source-connections"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _create(client, token, source_type: str, config: dict, name: str) -> str:
    resp = client.post(
        BASE,
        json={"name": name, "source_type": source_type, "config": config},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


_SF_CONFIG = {
    "account": "xy12345",
    "user": "svc_agnes",
    "database": "ANALYTICS",
    "warehouse": "WH_S",
    "auth_type": "key_pair",
}


def _snowflake(client, token, name="sf-kp") -> str:
    return _create(client, token, "snowflake", dict(_SF_CONFIG), name)


class TestStorePassphrase:
    def test_stored_under_the_connections_own_passphrase_key(self, seeded_app):
        from app.api.admin_source_connections import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "shh", "kind": "passphrase"},
            headers=_auth(token),
        )
        assert resp.status_code == 204, resp.text
        assert connection_secrets_repo().get(passphrase_secret_key(conn_id)) == "shh"

    def test_does_not_land_in_the_storage_slot(self, seeded_app):
        """The storage slot holds the private key. A passphrase written there
        would overwrite the key with its own passphrase."""
        from src.repositories import connection_secrets_repo

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        pem = "-----BEGIN PRIVATE KEY-----\nkey\n-----END PRIVATE KEY-----"
        assert (
            c.put(f"{BASE}/{conn_id}/secret", json={"value": pem, "kind": "storage"}, headers=_auth(token))
        ).status_code == 204
        assert (
            c.put(f"{BASE}/{conn_id}/secret", json={"value": "shh", "kind": "passphrase"}, headers=_auth(token))
        ).status_code == 204

        assert connection_secrets_repo().get(conn_id) == pem

    def test_two_connections_get_two_slots(self, seeded_app):
        from app.api.admin_source_connections import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        c, token = seeded_app["client"], seeded_app["admin_token"]
        first = _snowflake(c, token, name="sf-one")
        second = _snowflake(c, token, name="sf-two")
        c.put(f"{BASE}/{first}/secret", json={"value": "pass-one", "kind": "passphrase"}, headers=_auth(token))
        c.put(f"{BASE}/{second}/secret", json={"value": "pass-two", "kind": "passphrase"}, headers=_auth(token))

        assert connection_secrets_repo().get(passphrase_secret_key(first)) == "pass-one"
        assert connection_secrets_repo().get(passphrase_secret_key(second)) == "pass-two"

    def test_refused_for_a_non_snowflake_connection(self, seeded_app):
        """Same shape as ``master_token_only_for_keboola``: no other source
        type has a resolver that would ever read this slot, so accepting one
        would store a secret nothing can use."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _create(
            c,
            token,
            "databricks",
            {"host": "https://dbx.example.com", "warehouse_id": "wh1"},
            "dbx-pp",
        )

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "shh", "kind": "passphrase"},
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "passphrase_only_for_snowflake" in resp.text

    def test_an_empty_passphrase_is_accepted_and_stored(self, seeded_app):
        """The slot's third state: "this key is not encrypted". It has to be
        writable, or that is indistinguishable from "no per-connection
        setting" and the legacy instance-wide passphrase applies to a
        freshly-rotated unencrypted key (Devin Review on the PR)."""
        from app.secrets_vault import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "", "kind": "passphrase"},
            headers=_auth(token),
        )
        assert resp.status_code == 204, resp.text
        # Present-and-empty, NOT absent — the whole point.
        assert connection_secrets_repo().get(passphrase_secret_key(conn_id)) == ""
        assert connection_secrets_repo().has(passphrase_secret_key(conn_id)) is True

    def test_an_empty_value_is_still_refused_for_every_other_kind(self, seeded_app):
        """For a storage token or a master token an empty write is a
        mistake, not a statement — the carve-out is passphrase-only."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "", "kind": "storage"},
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "secret value required" in resp.text

    def test_an_empty_write_is_refused_before_the_snowflake_check(self, seeded_app):
        """Order matters only in what it reports: a non-snowflake connection
        asked for an empty passphrase should hear about the TYPE, which is
        the actual problem."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _create(
            c, token, "databricks", {"host": "https://dbx.example.com", "warehouse_id": "wh1"}, "dbx-empty"
        )

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "", "kind": "passphrase"},
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "passphrase_only_for_snowflake" in resp.text

    def test_unknown_kind_still_refused(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "x", "kind": "keyfile"},
            headers=_auth(token),
        )
        assert resp.status_code == 400
        assert "invalid_kind" in resp.text

    def test_status_reports_the_slot(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        before = c.get(f"{BASE}/{conn_id}", headers=_auth(token)).json()
        assert before["has_passphrase_secret"] is False
        assert before["passphrase_state"] == "absent"

        c.put(f"{BASE}/{conn_id}/secret", json={"value": "shh", "kind": "passphrase"}, headers=_auth(token))
        after = c.get(f"{BASE}/{conn_id}", headers=_auth(token)).json()
        assert after["has_passphrase_secret"] is True
        assert after["passphrase_state"] == "set"

    def test_an_empty_slot_is_its_own_state_not_a_stored_passphrase(self, seeded_app):
        """The slot exists-and-is-empty to mean "this key is not encrypted".
        Reporting that as `has_passphrase_secret` showed a stored passphrase
        for an unencrypted key and warned that rotating would clear one that
        does not exist (Devin Review on the PR)."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        c.put(f"{BASE}/{conn_id}/secret", json={"value": "", "kind": "passphrase"}, headers=_auth(token))
        row = c.get(f"{BASE}/{conn_id}", headers=_auth(token)).json()
        assert row["passphrase_state"] == "unencrypted"
        # …and it is NOT a stored passphrase, which is what the boolean means.
        assert row["has_passphrase_secret"] is False

    def test_the_list_endpoint_agrees_on_all_three_states(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        absent = _snowflake(c, token, name="sf-absent")
        empty = _snowflake(c, token, name="sf-empty")
        setp = _snowflake(c, token, name="sf-set")
        c.put(f"{BASE}/{empty}/secret", json={"value": "", "kind": "passphrase"}, headers=_auth(token))
        c.put(f"{BASE}/{setp}/secret", json={"value": "shh", "kind": "passphrase"}, headers=_auth(token))

        listed = {r["id"]: r for r in c.get(BASE, headers=_auth(token)).json()}
        assert listed[absent]["passphrase_state"] == "absent"
        assert listed[empty]["passphrase_state"] == "unencrypted"
        assert listed[setp]["passphrase_state"] == "set"
        for cid in (absent, empty, setp):
            detail = c.get(f"{BASE}/{cid}", headers=_auth(token)).json()
            assert detail["passphrase_state"] == listed[cid]["passphrase_state"]


class TestListAndDetailAgree:
    """``GET `` and ``GET /{id}`` must carry the same secret-status fields.

    They are annotated by two different helpers — ``_with_secret_status_many``
    (batched, list) and ``_with_secret_status`` (per row, create/detail/
    update) — and the first cut of #2438 added ``has_passphrase_secret`` to
    only the second, so the wizard and CLI (both list callers) could not see
    the slot at all (Devin Review + Copilot on the PR).

    The field set is DERIVED from the detail response rather than restated
    here, so a fourth slot added to one helper alone fails this without
    anyone remembering to update a literal list.
    """

    def test_the_two_responses_carry_the_same_secret_fields(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        detail = c.get(f"{BASE}/{conn_id}", headers=_auth(token)).json()
        listed = [r for r in c.get(BASE, headers=_auth(token)).json() if r["id"] == conn_id]
        assert listed, "the connection must appear in the list"

        secret_fields = {
            k for k in detail if k.startswith("has_") or k.startswith("chat_tools_") or k.startswith("passphrase_")
        }
        assert secret_fields <= set(listed[0]), (
            "the list endpoint is missing secret-status fields the detail endpoint reports: "
            f"{sorted(secret_fields - set(listed[0]))}"
        )

    def test_the_list_reports_a_stored_passphrase(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        before = [r for r in c.get(BASE, headers=_auth(token)).json() if r["id"] == conn_id][0]
        assert before["has_passphrase_secret"] is False

        c.put(f"{BASE}/{conn_id}/secret", json={"value": "shh", "kind": "passphrase"}, headers=_auth(token))
        after = [r for r in c.get(BASE, headers=_auth(token)).json() if r["id"] == conn_id][0]
        assert after["has_passphrase_secret"] is True

    def test_the_slots_are_reported_independently(self, seeded_app):
        """One `has_many` answers all three slots, so a bug in the key sets
        would show up as one slot's status bleeding into another's."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        c.put(f"{BASE}/{conn_id}/secret", json={"value": "pem", "kind": "storage"}, headers=_auth(token))

        row = [r for r in c.get(BASE, headers=_auth(token)).json() if r["id"] == conn_id][0]
        assert row["has_secret"] is True
        assert row["has_passphrase_secret"] is False
        assert row["has_master_secret"] is False


class TestClearPassphrase:
    def test_delete_clears_only_the_passphrase(self, seeded_app):
        from app.api.admin_source_connections import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        c.put(f"{BASE}/{conn_id}/secret", json={"value": "pem", "kind": "storage"}, headers=_auth(token))
        c.put(f"{BASE}/{conn_id}/secret", json={"value": "shh", "kind": "passphrase"}, headers=_auth(token))

        resp = c.delete(f"{BASE}/{conn_id}/secret?kind=passphrase", headers=_auth(token))
        assert resp.status_code == 204, resp.text
        assert connection_secrets_repo().get(passphrase_secret_key(conn_id)) is None
        assert connection_secrets_repo().get(conn_id) == "pem"

    def test_delete_is_idempotent(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        assert c.delete(f"{BASE}/{conn_id}/secret?kind=passphrase", headers=_auth(token)).status_code == 204

    def test_removing_the_connection_removes_the_slot(self, seeded_app):
        """A vault entry keyed on a connection that no longer exists is
        unreachable and never collected — the same reason the ``master`` slot
        is cleaned up on delete."""
        from app.api.admin_source_connections import passphrase_secret_key
        from src.repositories import connection_secrets_repo

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)
        c.put(f"{BASE}/{conn_id}/secret", json={"value": "shh", "kind": "passphrase"}, headers=_auth(token))

        assert c.delete(f"{BASE}/{conn_id}", headers=_auth(token)).status_code in (200, 204)
        assert connection_secrets_repo().get(passphrase_secret_key(conn_id)) is None


class TestTheTypeGateIsAsymmetricOnPurpose:
    """PUT refuses `kind=passphrase` off a non-Snowflake connection; DELETE
    accepts it. Devin Review flagged the asymmetry, and it is deliberate.

    Storing a secret nothing will ever read is a mistake worth naming.
    Deleting a slot that cannot exist is a no-op — refusing it would turn
    idempotent cleanup into an error every caller has to special-case by
    source type, for nothing. `master` has behaved this way since it was
    added, so `passphrase` follows it instead of introducing a second rule.

    Pinned so the next reader finds it decided rather than accidental.
    """

    def test_put_refuses_the_wrong_type(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _create(
            c, token, "databricks", {"host": "https://dbx.example.com", "warehouse_id": "wh1"}, "dbx-gate"
        )
        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "shh", "kind": "passphrase"},
            headers=_auth(token),
        )
        assert resp.status_code == 400

    def test_delete_accepts_it_as_a_no_op(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _create(
            c, token, "databricks", {"host": "https://dbx.example.com", "warehouse_id": "wh1"}, "dbx-gate2"
        )
        resp = c.delete(f"{BASE}/{conn_id}/secret?kind=passphrase", headers=_auth(token))
        assert resp.status_code == 204, resp.text

    def test_delete_treats_master_the_same_way(self, seeded_app):
        """The precedent `passphrase` is following — asserted here so a later
        change that tightens one has to confront the other."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token, name="sf-master-gate")

        assert (
            c.put(f"{BASE}/{conn_id}/secret", json={"value": "x", "kind": "master"}, headers=_auth(token))
        ).status_code == 400
        assert (c.delete(f"{BASE}/{conn_id}/secret?kind=master", headers=_auth(token))).status_code == 204


class TestChatToolsCopyIsUntouched:
    """Both secret branches used to key their chat-tools propagation on
    ``kind != "master"``, which a third kind silently joined: storing a
    passphrase would have overwritten the agent's storage-token copy with it,
    and clearing one would have cut that project's chat tools off. The gate
    is ``kind == "storage"`` now, and these pin it.

    The store half only bites when a derived chat-tools source EXISTS (the
    old code guarded the copy on that), so these stub one in — without it the
    test would pass against the old code too and prove nothing.
    """

    @pytest.fixture
    def chat_tools_spy(self, monkeypatch):
        class _Spy:
            def __init__(self):
                self.writes: list[tuple] = []
                self.deletes: list[str] = []

            def upsert(self, source_id, value):
                self.writes.append((source_id, value))

            def delete(self, source_id):
                self.deletes.append(source_id)

        spy = _Spy()
        monkeypatch.setattr("app.api.admin_source_connections.shared_secrets_repo", lambda: spy)
        # A derived source that exists and is enabled — the state in which the
        # old `kind != "master"` gate would have propagated.
        monkeypatch.setattr(
            "app.api.admin_source_connections.mcp_sources_repo",
            lambda: type(
                "_Sources",
                (),
                {
                    "get": staticmethod(lambda sid: {"id": sid, "enabled": True}),
                    "update": staticmethod(lambda *a, **kw: None),
                },
            )(),
        )
        return spy

    def test_store_does_not_resync_the_chat_tools_copy(self, seeded_app, chat_tools_spy):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "shh", "kind": "passphrase"},
            headers=_auth(token),
        )
        assert resp.status_code == 204, resp.text
        assert chat_tools_spy.writes == []

    def test_store_of_a_storage_secret_still_resyncs(self, seeded_app, chat_tools_spy):
        """The complement: narrowing the gate to ``storage`` must not have
        broken the propagation it exists for."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.put(
            f"{BASE}/{conn_id}/secret",
            json={"value": "pem", "kind": "storage"},
            headers=_auth(token),
        )
        assert resp.status_code == 204, resp.text
        assert [value for _sid, value in chat_tools_spy.writes] == ["pem"]

    def test_clear_does_not_disable_chat_tools(self, seeded_app, chat_tools_spy):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.delete(f"{BASE}/{conn_id}/secret?kind=passphrase", headers=_auth(token))
        assert resp.status_code == 204, resp.text
        assert chat_tools_spy.deletes == []

    def test_clear_of_a_storage_secret_still_cuts_the_copy(self, seeded_app, chat_tools_spy):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn_id = _snowflake(c, token)

        resp = c.delete(f"{BASE}/{conn_id}/secret?kind=storage", headers=_auth(token))
        assert resp.status_code == 204, resp.text
        assert chat_tools_spy.deletes != []
