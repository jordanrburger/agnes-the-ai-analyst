import pytest

from app.api import query


@pytest.fixture
def sf_rows():
    return [{"id": "sf_orders", "name": "sf_orders", "source_type": "snowflake", "bucket": "S", "source_table": "T"}]


def test_sf_unregistered(sf_rows):
    detail = query._sf_path_refusal("s", "missing", rows=sf_rows, repo=None, is_admin=False, accessible_set=set())
    assert detail["reason"] == "sf_path_not_registered"


def test_sf_registered_not_granted(sf_rows, monkeypatch):
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    detail = query._sf_path_refusal("S", "T", rows=sf_rows, repo=None, is_admin=False, accessible_set=set())
    assert detail["reason"] == "sf_path_access_denied"


def test_sf_registered_granted(sf_rows, monkeypatch):
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    assert (
        query._sf_path_refusal("S", "T", rows=sf_rows, repo=None, is_admin=False, accessible_set={"sf_orders"}) is None
    )


def test_sf_lowercased_path_matches_uppercase_registration(sf_rows, monkeypatch):
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    assert (
        query._sf_path_refusal("s", "t", rows=sf_rows, repo=None, is_admin=False, accessible_set={"sf_orders"}) is None
    )


def test_sf_admin_skips_grant(sf_rows, monkeypatch):
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    assert query._sf_path_refusal("S", "T", rows=sf_rows, repo=None, is_admin=True, accessible_set=None) is None


@pytest.fixture
def kbc_rows():
    return [
        {
            "id": "kbc_orders",
            "name": "orders",
            "source_type": "keboola",
            "bucket": "in.c-Sales",
            "source_table": "in.c-Sales.Orders",
        },
        {
            "id": "kbc_secret",
            "name": "secret",
            "source_type": "keboola",
            "bucket": "in.c-HR",
            "source_table": "Payroll",
            "access_policy_sql": "SELECT 1",
        },
    ]


def test_kbc_unregistered(kbc_rows):
    detail = query._kbc_path_refusal(
        "in.c-sales", "missing", rows=kbc_rows, repo=None, is_admin=False, accessible_set=set()
    )
    assert detail["reason"] == "kbc_path_not_registered"


def test_kbc_lowercased_full_id_registration_granted(kbc_rows):
    assert (
        query._kbc_path_refusal(
            "in.c-sales", "orders", rows=kbc_rows, repo=None, is_admin=False, accessible_set={"kbc_orders"}
        )
        is None
    )


def test_kbc_not_granted(kbc_rows):
    detail = query._kbc_path_refusal(
        "in.c-sales", "orders", rows=kbc_rows, repo=None, is_admin=False, accessible_set=set()
    )
    assert detail["reason"] == "kbc_path_access_denied"


def test_kbc_policied(kbc_rows):
    detail = query._kbc_path_refusal(
        "in.c-hr", "payroll", rows=kbc_rows, repo=None, is_admin=False, accessible_set={"kbc_secret"}
    )
    assert detail["reason"] == "kbc_path_policied"
    assert detail["registered_as"] == "secret"


class _BqRepo:
    def __init__(self, rows):
        self.rows = rows

    def find_by_bq_path(self, bucket, source_table):
        return next(
            (
                r
                for r in self.rows
                if (r.get("bucket") or "").lower() == bucket.lower()
                and (r.get("source_table") or "").lower() == source_table.lower()
            ),
            None,
        )


@pytest.fixture
def bq_rows():
    return [
        {
            "id": "bq_ue",
            "name": "ue",
            "source_type": "bigquery",
            "query_mode": "remote",
            "bucket": "Finance",
            "source_table": "UE",
        }
    ]


def test_bq_unregistered(bq_rows):
    detail = query._bq_path_refusal(
        "finance",
        "missing",
        rows=bq_rows,
        repo=_BqRepo(bq_rows),
        is_admin=False,
        accessible_set=set(),
        data_project="p",
    )
    assert detail["reason"] == "bq_path_not_registered"


def test_bq_not_granted(bq_rows):
    detail = query._bq_path_refusal(
        "finance", "ue", rows=bq_rows, repo=_BqRepo(bq_rows), is_admin=False, accessible_set=set(), data_project="p"
    )
    assert detail["reason"] == "bq_path_access_denied"


def test_bq_lowercased_granted(bq_rows):
    assert (
        query._bq_path_refusal(
            "finance",
            "ue",
            rows=bq_rows,
            repo=_BqRepo(bq_rows),
            is_admin=False,
            accessible_set={"bq_ue"},
            data_project="p",
        )
        is None
    )


def test_bq_admin_needs_registration_only(bq_rows):
    assert (
        query._bq_path_refusal(
            "finance", "ue", rows=bq_rows, repo=_BqRepo(bq_rows), is_admin=True, accessible_set=None, data_project="p"
        )
        is None
    )


@pytest.fixture
def dbx_rows():
    return [
        {
            "id": "dbx_orders",
            "name": "orders",
            "source_type": "databricks",
            "query_mode": "remote",
            "bucket": "Sales",
            "source_table": "Orders",
        }
    ]


def test_dbx_unregistered(dbx_rows):
    detail = query._dbx_path_refusal(
        "sales", "missing", rows=dbx_rows, repo=None, is_admin=False, accessible_set=set(), default_catalog="main"
    )
    assert detail["reason"] == "databricks_table_not_registered"


def test_dbx_not_granted(dbx_rows):
    detail = query._dbx_path_refusal(
        "sales", "orders", rows=dbx_rows, repo=None, is_admin=False, accessible_set=set(), default_catalog="main"
    )
    assert detail["reason"] == "databricks_access_denied"


def test_dbx_granted(dbx_rows):
    assert (
        query._dbx_path_refusal(
            "sales",
            "orders",
            rows=dbx_rows,
            repo=None,
            is_admin=False,
            accessible_set={"dbx_orders"},
            default_catalog="main",
        )
        is None
    )


class _ListRepo:
    def __init__(self, by_source):
        self.by_source = by_source

    def list_by_source(self, source_type):
        return list(self.by_source.get(source_type, []))


def test_dispatch_unknown_remote_alias_refused_for_non_admin(monkeypatch):
    monkeypatch.setattr(query, "_caller_is_unrestricted_admin", lambda user, conn: False)
    check = query._source_path_refusal_for({"id": "u"}, None, [])
    refusal = check("other_remote", "s", "t")
    assert refusal is not None and refusal.status == 403


def test_dispatch_unknown_remote_alias_allowed_for_admin(monkeypatch):
    monkeypatch.setattr(query, "_caller_is_unrestricted_admin", lambda user, conn: True)
    check = query._source_path_refusal_for({"id": "u"}, None, None)
    assert check("other_remote", "s", "t") is None


def test_dispatch_sf_maps_detail_to_refusal(monkeypatch, sf_rows):
    monkeypatch.setattr(query, "_caller_is_unrestricted_admin", lambda user, conn: False)
    monkeypatch.setattr(query, "_policied_row_over_physical_source", lambda *a, **k: None)
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _ListRepo({"snowflake": sf_rows}))
    check = query._source_path_refusal_for({"id": "u"}, None, [])
    refusal = check("sf", "s", "t")
    assert refusal.code == "sf_path_access_denied"
    assert refusal.status == 403
    assert refusal.subject_detail["reason"] == "sf_path_access_denied"
    missing = check("sf", "s", "nope")
    assert missing.code == "sf_path_not_registered"
    assert "registered table" in missing.message


def test_dispatch_kbc_granted(monkeypatch, kbc_rows):
    monkeypatch.setattr(query, "_caller_is_unrestricted_admin", lambda user, conn: False)
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _ListRepo({"keboola": kbc_rows}))
    check = query._source_path_refusal_for({"id": "u"}, None, ["kbc_orders"])
    assert check("kbc", "in.c-sales", "orders") is None
