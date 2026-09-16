"""The gate that decides whether a suggested question is worth offering.

A data package's ``example_questions`` are admin-authored and specific, which
is what makes them better than the categories they replaced and exactly what
makes them worse than nothing when the data behind them is gone. These pin the
three decisions that are easy to get backwards:

  * an unpinned table is not "unhealthy", it is "nothing to check";
  * an unreadable pinned source withholds its package's questions;
  * a failure to FIND OUT withholds nothing at all.

The last one is the subtle one. Fail-closed is right per row on the admin
dashboard, where the only cost is a green tick that stays grey. Here the cost
is every reader's suggestions disappearing because a vault call timed out, so
"could not determine" has to stay distinguishable from "determined: broken".
"""

from __future__ import annotations

import pytest

from app.web import router as web_router


class _Repo:
    def __init__(self, members, pinned):
        self._members, self._pinned = members, pinned

    def list_member_ids_bulk(self):
        return self._members

    def list_connection_ids_bulk(self):
        return self._pinned


@pytest.fixture
def gate(monkeypatch):
    """Drive `_chat_ready_packages` over fake repo maps."""

    def run(members, pinned, readable, *, readable_raises=False, repo_raises=False):
        import src.repositories as repos

        def _repo():
            if repo_raises:
                raise RuntimeError("registry unavailable")
            return _Repo(members, pinned)

        def _readable():
            if readable_raises:
                raise RuntimeError("vault unreachable")
            return set(readable)

        monkeypatch.setattr(repos, "data_packages_repo", _repo)
        monkeypatch.setattr("app.services.admin_dashboard.readable_connection_ids", _readable)
        return web_router._chat_ready_packages()

    return run


def test_a_package_whose_pinned_sources_are_readable_is_ready(gate):
    assert gate({"p1": ["t1"]}, {"p1": ["c1"]}, {"c1"}) == {"p1"}


def test_a_package_with_an_unreadable_source_is_withheld(gate):
    assert gate({"p1": ["t1"]}, {"p1": ["c1"]}, set()) == set()


def test_one_bad_source_withholds_the_whole_package(gate):
    """Not "some of it works". A question is authored against the package, and
    nothing here knows which table it needs."""
    assert gate({"p1": ["t1", "t2"]}, {"p1": ["c1", "c2"]}, {"c1"}) == set()


def test_an_unpinned_table_does_not_block(gate):
    """A NULL ``connection_id`` is the internal / BigQuery / webhook case:
    local parquet or ambient auth, readable with no connection secret. The
    column arrived in v79 with no backfill, so reading "unknown" as "broken"
    would suppress those packages on every upgraded instance, forever."""
    assert gate({"p1": ["t1"]}, {}, set()) == {"p1"}


def test_a_package_holding_no_tables_is_not_ready(gate):
    """Authored, named, granted — and empty. It is a plan, not a dataset."""
    assert gate({"p1": []}, {}, {"c1"}) == set()


def test_a_package_absent_from_the_member_map_is_not_ready(gate):
    assert gate({}, {"p1": ["c1"]}, {"c1"}) == set()


def test_mixed_packages_are_gated_independently(gate):
    ready = gate(
        {"good": ["t1"], "bad": ["t2"], "unpinned": ["t3"]},
        {"good": ["c1"], "bad": ["c2"]},
        {"c1"},
    )
    assert ready == {"good", "unpinned"}


def test_a_vault_that_cannot_answer_withholds_NOTHING(gate):
    """The fail-open, and the reason it is not a fail-closed.

    A landing page that answers a registry blip by hiding every suggestion
    has turned a monitoring problem into a product one — and worse, tells
    admins by name that working sources "can't be read right now"."""
    assert gate({"p1": ["t1"]}, {"p1": ["c1"]}, set(), readable_raises=True) is None


def test_a_registry_that_cannot_answer_withholds_NOTHING(gate):
    assert gate({}, {}, set(), repo_raises=True) is None


def test_none_is_not_the_same_as_the_empty_set(gate):
    """Both are falsy, and the call sites branch on `is not None` for exactly
    this reason: an empty set gates everything out, None gates nothing."""
    determined_none_ready = gate({"p1": ["t1"]}, {"p1": ["c1"]}, set())
    could_not_tell = gate({"p1": ["t1"]}, {"p1": ["c1"]}, set(), readable_raises=True)
    assert determined_none_ready == set()
    assert could_not_tell is None


class TestWhatCountsAsAReadableConnection:
    """`readable_connection_ids` is the third gate's whole evidence, so what
    it treats as a credential decides which questions reach the page.

    A `token_env` names an environment variable rather than holding a token.
    The helper counted every row with a NON-EMPTY NAME as readable, so a
    connection pointing at a variable this process never had was "readable"
    and its packages' questions were offered against a source that cannot
    authenticate (review on #2389).
    """

    def _ids(self, monkeypatch, rows, *, vault=frozenset()):
        import src.repositories as repos

        class _Conns:
            def list(self):
                return list(rows)

        class _Secrets:
            def has_many(self, ids):
                return {i for i in ids if i in vault}

        monkeypatch.setattr(repos, "source_connections_repo", lambda: _Conns())
        monkeypatch.setattr(repos, "connection_secrets_repo", lambda: _Secrets())
        from app.services.admin_dashboard import readable_connection_ids

        return readable_connection_ids()

    def test_a_named_variable_with_a_value_is_readable(self, monkeypatch):
        monkeypatch.setenv("AGNES_TEST_TOKEN", "t0ken")
        assert self._ids(monkeypatch, [{"id": "c1", "token_env": "AGNES_TEST_TOKEN"}]) == {"c1"}

    def test_a_named_variable_that_is_unset_is_not(self, monkeypatch):
        monkeypatch.delenv("AGNES_TEST_TOKEN", raising=False)
        assert self._ids(monkeypatch, [{"id": "c1", "token_env": "AGNES_TEST_TOKEN"}]) == set()

    def test_an_empty_value_is_not_a_credential(self, monkeypatch):
        monkeypatch.setenv("AGNES_TEST_TOKEN", "   ")
        assert self._ids(monkeypatch, [{"id": "c1", "token_env": "AGNES_TEST_TOKEN"}]) == set()

    def test_a_row_with_no_token_env_still_falls_through_to_the_vault(self, monkeypatch):
        """The behaviour that must not change: the vault is where most
        connections keep their secret."""
        assert self._ids(monkeypatch, [{"id": "c1", "token_env": ""}], vault={"c1"}) == {"c1"}

    def test_an_unset_variable_can_still_be_rescued_by_the_vault(self, monkeypatch):
        """A row is not written off for naming a variable that is absent —
        it goes through the vault lookup like any other."""
        monkeypatch.delenv("AGNES_TEST_TOKEN", raising=False)
        assert self._ids(monkeypatch, [{"id": "c1", "token_env": "AGNES_TEST_TOKEN"}], vault={"c1"}) == {"c1"}

    def test_no_connections_is_not_an_error(self, monkeypatch):
        assert self._ids(monkeypatch, []) == set()


class TestTheTwoReadersAgree:
    """One rule, two callers, and they gave opposite answers.

    `connection_is_readable` (used by /admin's setup steps) accepted a
    `token_env` NAME; `readable_connection_ids` (used by this gate) required
    that variable to hold a VALUE. With the variable unset, setup told an admin
    the source was healthy while the landing quietly withheld its questions —
    the exact split the shared helper's docstring says it exists to prevent.

    Driven as a PAIR over the same rows, because either function alone can be
    right while the two still disagree.
    """

    def _both(self, monkeypatch, row, *, vault=frozenset()):
        import src.repositories as repos
        from app.services.admin_dashboard import connection_is_readable, readable_connection_ids

        class _Conns:
            def list(self):
                return [row]

        class _Secrets:
            def has_many(self, ids):
                return {i for i in ids if i in vault}

            def has(self, cid):
                return cid in vault

        monkeypatch.setattr(repos, "source_connections_repo", lambda: _Conns())
        monkeypatch.setattr(repos, "connection_secrets_repo", lambda: _Secrets())
        return connection_is_readable(row), row["id"] in readable_connection_ids()

    def test_an_unset_variable_is_unreadable_to_both(self, monkeypatch):
        monkeypatch.delenv("AGNES_TEST_TOKEN", raising=False)
        one, bulk = self._both(monkeypatch, {"id": "c1", "token_env": "AGNES_TEST_TOKEN"})
        assert (one, bulk) == (False, False)

    def test_a_set_variable_is_readable_to_both(self, monkeypatch):
        monkeypatch.setenv("AGNES_TEST_TOKEN", "t0ken")
        one, bulk = self._both(monkeypatch, {"id": "c1", "token_env": "AGNES_TEST_TOKEN"})
        assert (one, bulk) == (True, True)

    def test_the_vault_still_answers_for_both(self, monkeypatch):
        one, bulk = self._both(monkeypatch, {"id": "c1", "token_env": ""}, vault={"c1"})
        assert (one, bulk) == (True, True)

    def test_an_unset_variable_rescued_by_the_vault_reads_the_same_way(self, monkeypatch):
        monkeypatch.delenv("AGNES_TEST_TOKEN", raising=False)
        one, bulk = self._both(monkeypatch, {"id": "c1", "token_env": "AGNES_TEST_TOKEN"}, vault={"c1"})
        assert (one, bulk) == (True, True)

    def test_nothing_anywhere_is_unreadable_to_both(self, monkeypatch):
        one, bulk = self._both(monkeypatch, {"id": "c1", "token_env": ""})
        assert (one, bulk) == (False, False)


class TestACredentialCanLiveInConfig:
    """`token_env` is a column, not the only place a credential is named.

    SharePoint keeps a certificate and Snowflake a key pair as `*_env` keys
    inside `config`. Reading only the column reported those sources as
    unreadable and withheld their packages' questions — the safe direction to
    be wrong in, but on an instance where every source authenticates that way
    it withholds the entire page.
    """

    def _both(self, monkeypatch, config, *, token_env=None):
        import src.repositories as repos
        from app.services.admin_dashboard import connection_is_readable, readable_connection_ids

        row = {"id": "c1", "token_env": token_env, "config": config}

        class _Conns:
            def list(self):
                return [row]

        class _Secrets:
            def has_many(self, ids):
                return set()

            def has(self, cid):
                return False

        monkeypatch.setattr(repos, "source_connections_repo", lambda: _Conns())
        monkeypatch.setattr(repos, "connection_secrets_repo", lambda: _Secrets())
        return connection_is_readable(row), "c1" in readable_connection_ids()

    def test_a_private_key_env_that_is_set_counts(self, monkeypatch):
        monkeypatch.setenv("SF_KEY", "-----BEGIN PRIVATE KEY-----")
        assert self._both(monkeypatch, {"private_key_env": "SF_KEY"}) == (True, True)

    def test_a_certificate_env_that_is_set_counts(self, monkeypatch):
        monkeypatch.setenv("SP_CERT", "cert-body")
        assert self._both(monkeypatch, {"cert_private_key_env": "SP_CERT"}) == (True, True)

    def test_an_unset_credential_env_does_not(self, monkeypatch):
        monkeypatch.delenv("SF_KEY", raising=False)
        assert self._both(monkeypatch, {"private_key_env": "SF_KEY"}) == (False, False)

    def test_a_passphrase_alone_cannot_vouch_for_a_key_pair(self, monkeypatch):
        """A key-pair passphrase unlocks a private key and authenticates
        nothing on its own. `private_key_passphrase_env` matches the `key`
        hint, so without this exclusion a set passphrase reported a Snowflake
        connection readable while its `private_key_env` was unset."""
        monkeypatch.setenv("SF_PASS", "hunter2")
        monkeypatch.delenv("SF_KEY", raising=False)
        cfg = {"private_key_env": "SF_KEY", "private_key_passphrase_env": "SF_PASS"}
        assert self._both(monkeypatch, cfg) == (False, False)
        monkeypatch.setenv("SF_KEY", "-----BEGIN PRIVATE KEY-----")
        assert self._both(monkeypatch, cfg) == (True, True)

    def test_a_non_credential_env_key_cannot_vouch_for_a_connection(self, monkeypatch):
        """`deployment_env` names a deployment, not a secret. Letting any
        `*_env` key count is the one direction this check must not fail in."""
        monkeypatch.setenv("prod", "yes")
        assert self._both(monkeypatch, {"deployment_env": "prod"}) == (False, False)

    def test_a_config_that_is_not_a_mapping_is_harmless(self, monkeypatch):
        assert self._both(monkeypatch, "not-a-dict") == (False, False)
        assert self._both(monkeypatch, None) == (False, False)
