import pytest

from connectors.bigquery.access import BqAccess, BqProjects


def test_client_is_built_once_per_access_object():
    built = []

    def factory(projects):
        built.append(projects)
        return object()

    bq = BqAccess(BqProjects(billing="b", data="d"), client_factory=factory)
    assert bq.client() is bq.client()
    assert len(built) == 1


def test_a_factory_failure_is_not_cached():
    attempts = []

    def factory(projects):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("no credentials yet")
        return object()

    bq = BqAccess(BqProjects(billing="b", data="d"), client_factory=factory)
    with pytest.raises(RuntimeError):
        bq.client()
    assert bq.client() is bq.client()
    assert len(attempts) == 2
