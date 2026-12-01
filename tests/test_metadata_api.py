"""Tests for admin metadata API — column metadata CRUD and push."""

from unittest.mock import AsyncMock

import pytest


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _register_table(c, token, table_name="test_table"):
    """Helper to register a table in the registry."""
    resp = c.post(
        "/api/admin/register-table",
        json={
            "name": table_name,
            "source_type": "keboola",
            "bucket": "in.c-test",
            "source_table": table_name,
            "query_mode": "local",
        },
        headers=_auth(token),
    )
    return resp.json().get("id", table_name.lower())


class TestGetMetadata:
    def test_get_metadata_empty(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/api/admin/metadata/some_table", headers=_auth(token))
        assert resp.status_code == 200
        data = resp.json()
        assert data["table_id"] == "some_table"
        assert "columns" in data
        assert isinstance(data["columns"], list)

    def test_get_metadata_requires_auth(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/api/admin/metadata/some_table")
        assert resp.status_code == 401

    def test_get_metadata_analyst_gets_403(self, seeded_app):
        c = seeded_app["client"]
        admin_token = seeded_app["admin_token"]
        table_id = _register_table(c, admin_token, "ungranted_meta")
        seeded = c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "secret_col", "description": "Hidden description"}]},
            headers=_auth(admin_token),
        )
        assert seeded.status_code == 200

        resp = c.get(f"/api/admin/metadata/{table_id}", headers=_auth(seeded_app["analyst_token"]))

        assert resp.status_code == 403
        assert "secret_col" not in resp.text
        assert "Hidden description" not in resp.text

    def test_get_metadata_analyst_with_table_grant_still_gets_403(self, seeded_app):
        from src.db import get_system_db
        from src.rbac import can_access_table
        from tests.conftest import grant_table_via_package

        c = seeded_app["client"]
        admin_token = seeded_app["admin_token"]
        table_id = _register_table(c, admin_token, "granted_meta")
        seeded = c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "amount", "description": "Order amount"}]},
            headers=_auth(admin_token),
        )
        assert seeded.status_code == 200
        conn = get_system_db()
        try:
            grant_table_via_package(conn, table_id, "analyst1")
            assert can_access_table({"id": "analyst1", "email": "analyst@test.com"}, table_id, conn)
        finally:
            conn.close()

        resp = c.get(f"/api/admin/metadata/{table_id}", headers=_auth(seeded_app["analyst_token"]))

        assert resp.status_code == 403
        assert "Order amount" not in resp.text


class TestSaveMetadata:
    def test_save_column_metadata_as_admin(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "orders_meta")

        resp = c.post(
            f"/api/admin/metadata/{table_id}",
            json={
                "columns": [
                    {"column_name": "id", "basetype": "INTEGER", "description": "Primary key", "confidence": "manual"},
                    {"column_name": "name", "basetype": "VARCHAR", "description": "Customer name"},
                ]
            },
            headers=_auth(token),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["count"] == 2

    def test_save_metadata_unregistered_table_returns_404(self, seeded_app):
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        table_id = "unregistered_metadata_table"
        path = f"/api/admin/metadata/{table_id}"

        saved = c.post(
            path,
            json={"columns": [{"column_name": "id", "description": "Primary key"}]},
            headers=headers,
        )
        assert saved.status_code == 404
        assert saved.json() == {"detail": f"Table not found: {table_id}"}

        fetched = c.get(path, headers=headers)
        assert fetched.status_code == 200
        assert fetched.json() == {"table_id": table_id, "columns": []}

    def test_save_metadata_analyst_gets_403(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.post(
            "/api/admin/metadata/some_table",
            json={"columns": [{"column_name": "id", "basetype": "INTEGER"}]},
            headers=_auth(token),
        )
        assert resp.status_code == 403

    def test_save_metadata_requires_auth(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post(
            "/api/admin/metadata/some_table",
            json={"columns": [{"column_name": "id"}]},
        )
        assert resp.status_code == 401

    def test_save_metadata_missing_columns_returns_422(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post(
            "/api/admin/metadata/some_table",
            json={},  # missing 'columns'
            headers=_auth(token),
        )
        assert resp.status_code == 422

    def test_save_then_get_metadata(self, seeded_app):
        """Save metadata then verify it can be retrieved."""
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "round_trip_table")

        c.post(
            f"/api/admin/metadata/{table_id}",
            json={
                "columns": [
                    {"column_name": "amount", "basetype": "DECIMAL", "description": "Order amount"},
                ]
            },
            headers=_auth(token),
        )

        resp = c.get(f"/api/admin/metadata/{table_id}", headers=_auth(token))
        assert resp.status_code == 200
        columns = resp.json()["columns"]
        assert len(columns) >= 1
        col_names = [c_["column_name"] for c_ in columns]
        assert "amount" in col_names


class TestPushMetadata:
    def test_push_metadata_table_not_found_returns_404(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.post("/api/admin/metadata/nonexistent_table/push", headers=_auth(token))
        assert resp.status_code == 404

    def test_push_metadata_non_keboola_returns_400(self, seeded_app, monkeypatch):
        """Push is only supported for keboola tables.

        Registering a BQ row through the API now requires a configured
        BQ project + dataset + source_table (issue #108 M1 added strict
        validation), so we seed the row directly via the repository to
        keep this test focused on the push-path behavior under test.
        """
        from src.db import get_system_db
        from src.repositories.table_registry import TableRegistryRepository

        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        conn = get_system_db()
        try:
            TableRegistryRepository(conn).register(
                id="bq_table",
                name="bq_table",
                source_type="bigquery",
                bucket="analytics",
                source_table="bq_table",
                query_mode="remote",
                profile_after_sync=False,
            )
        finally:
            conn.close()

        resp = c.post("/api/admin/metadata/bq_table/push", headers=_auth(token))
        assert resp.status_code == 400
        assert "keboola" in resp.json()["detail"].lower()

    def test_push_metadata_analyst_gets_403(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.post("/api/admin/metadata/some_table/push", headers=_auth(token))
        assert resp.status_code == 403

    def test_push_metadata_requires_auth(self, seeded_app):
        c = seeded_app["client"]
        resp = c.post("/api/admin/metadata/some_table/push")
        assert resp.status_code == 401

    @pytest.mark.parametrize("column_name", ["../../buckets/x", "a?b", "a#b"])
    def test_push_rejects_invalid_keboola_column_names_before_request(self, seeded_app, monkeypatch, column_name):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "invalid_column_push")
        saved = c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": column_name, "description": "Column"}]},
            headers=_auth(token),
        )
        assert saved.status_code == 200
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "storage-token")
        post = AsyncMock()

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                return await post(*args, **kwargs)

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        post.return_value = type("Response", (), {"status_code": 200, "text": ""})()

        response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["pushed"] == 0
        assert response.json()["errors"] == [f"{column_name!r}: not a valid Keboola column name"]
        post.assert_not_awaited()

    def test_push_error_uses_safe_status_and_structured_identifiers(self, seeded_app, monkeypatch, caplog):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_safe_error")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "order_id", "description": "Column"}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")
        response_obj = type(
            "Response",
            (),
            {
                "status_code": 400,
                "text": '{"error":"secret-looking text TOKEN123","code":"storage.tables.notFound","exceptionId":"exception-abc123"}',
                "json": lambda self: {
                    "error": "secret-looking text TOKEN123",
                    "code": "storage.tables.notFound",
                    "exceptionId": "exception-abc123",
                },
            },
        )()

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                return response_obj

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        with caplog.at_level("WARNING", logger="app.api.metadata"):
            response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        error = response.json()["errors"][0]
        assert error.startswith("order_id: 400")
        assert "storage.tables.notFound" in error
        assert "exception-abc123" in error
        assert "secret-looking text" not in error
        assert "TOKEN123" not in error
        assert "TOKEN123" not in caplog.text

    def test_push_error_omits_invalid_structured_identifiers(self, seeded_app, monkeypatch):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_invalid_code")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "order_id", "description": "Column"}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")
        body = {"error": "private", "code": "invalid code", "exceptionId": "x" * 500}

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                return type("Response", (), {"status_code": 400, "text": str(body), "json": lambda self: body})()

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["errors"] == ["order_id: 400"]

    def test_push_skips_an_invalid_column_with_nothing_to_push_without_an_error(self, seeded_app, monkeypatch):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_empty_invalid")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "a/b", "description": ""}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                raise AssertionError("no request expected")

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["pushed"] == 0
        assert "errors" not in response.json()

    def test_push_error_never_echoes_an_identifier_carrying_the_token(self, seeded_app, monkeypatch):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_token_code")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "order_id", "description": "Column"}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")
        body = {"code": "TOKEN123", "exceptionId": "exception-abc123"}

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                return type("Response", (), {"status_code": 400, "text": str(body), "json": lambda self: body})()

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["errors"] == ["order_id: 400 (exceptionId=exception-abc123)"]
        assert "TOKEN123" not in response.text

    @pytest.mark.parametrize(("column_name", "segment"), [("unit price", "unit%20price"), ("v.2", "v.2")])
    def test_push_sends_unusual_but_safe_column_names_encoded(self, seeded_app, monkeypatch, column_name, segment):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_unusual_column")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": column_name, "description": "Column"}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")
        seen = []

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, url, *args, **kwargs):
                seen.append(url)
                return type("Response", (), {"status_code": 200, "text": ""})()

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["pushed"] == 1
        assert seen[0].endswith(f"/columns/{segment}/metadata")

    def test_push_non_json_error_is_not_echoed_and_log_is_redacted(self, seeded_app, monkeypatch, caplog):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_non_json")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "order_id", "description": "Column"}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")
        body = "<html>proxy echoed X-StorageApi-Token: TOKEN123</html>"

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                return type(
                    "Response",
                    (),
                    {"status_code": 502, "text": body, "json": lambda self: (_ for _ in ()).throw(ValueError())},
                )()

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        with caplog.at_level("WARNING", logger="app.api.metadata"):
            response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["errors"] == ["order_id: 502"]
        assert "TOKEN123" not in response.text
        assert "TOKEN123" not in caplog.text
        assert "<redacted-storage-token>" in caplog.text
        assert "kbc.example" in caplog.text
        assert "/v2/storage/" not in caplog.text

    def test_push_transport_error_only_returns_exception_class(self, seeded_app, monkeypatch):
        import app.api.metadata as metadata_api

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        table_id = _register_table(c, token, "metadata_push_transport_error")
        c.post(
            f"/api/admin/metadata/{table_id}",
            json={"columns": [{"column_name": "order_id", "description": "Column"}]},
            headers=_auth(token),
        )
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "TOKEN123")

        class FakeAsyncClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, *args, **kwargs):
                raise metadata_api.httpx.ConnectError("proxy echoed TOKEN123")

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)
        response = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))

        assert response.status_code == 200
        assert response.json()["errors"] == ["order_id: request error — ConnectError"]
        assert "TOKEN123" not in response.text

    def test_push_metadata_encodes_source_table_segment_and_preserves_valid_names(self, seeded_app, monkeypatch):
        import app.api.metadata as metadata_api
        from src.db import get_system_db
        from src.repositories.table_registry import TableRegistryRepository

        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        conn = get_system_db()
        try:
            registry = TableRegistryRepository(conn)
            registry.register(
                id="slash_source_table",
                name="slash_source_table",
                source_type="keboola",
                bucket="in.c-main",
                source_table="folder/orders",
                query_mode="local",
                profile_after_sync=False,
            )
            registry.register(
                id="normal_source_table",
                name="normal_source_table",
                source_type="keboola",
                bucket="in.c-main",
                source_table="orders",
                query_mode="local",
                profile_after_sync=False,
            )
        finally:
            conn.close()
        saved = c.post(
            "/api/admin/metadata/slash_source_table",
            json={
                "columns": [
                    {"column_name": "order_id", "description": "ID"},
                    {"column_name": "net-amount", "description": "Amount"},
                ]
            },
            headers=_auth(token),
        )
        assert saved.status_code == 200
        saved = c.post(
            "/api/admin/metadata/normal_source_table",
            json={
                "columns": [
                    {"column_name": "order_id", "description": "ID"},
                    {"column_name": "net-amount", "description": "Amount"},
                ]
            },
            headers=_auth(token),
        )
        assert saved.status_code == 200
        monkeypatch.setenv("KBC_STACK_URL", "https://kbc.example")
        monkeypatch.setenv("KBC_STORAGE_TOKEN", "storage-token")
        requested_urls = []

        class FakeAsyncClient:
            def __init__(self):
                self.statuses = iter((200, 201, 200, 201))

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, traceback):
                return None

            async def post(self, url, **kwargs):
                requested_urls.append(url)
                return type("Response", (), {"status_code": next(self.statuses), "text": ""})()

        monkeypatch.setattr(metadata_api.httpx, "AsyncClient", FakeAsyncClient)

        response = c.post("/api/admin/metadata/slash_source_table/push", headers=_auth(token))
        normal_response = c.post("/api/admin/metadata/normal_source_table/push", headers=_auth(token))

        assert response.status_code == 200
        assert normal_response.status_code == 200
        assert response.json()["pushed"] == 2
        assert normal_response.json()["pushed"] == 2
        assert "errors" not in response.json()
        assert "errors" not in normal_response.json()
        assert sorted(requested_urls) == [
            "https://kbc.example/v2/storage/tables/in.c-main.folder%2Forders/columns/net-amount/metadata",
            "https://kbc.example/v2/storage/tables/in.c-main.folder%2Forders/columns/order_id/metadata",
            "https://kbc.example/v2/storage/tables/in.c-main.orders/columns/net-amount/metadata",
            "https://kbc.example/v2/storage/tables/in.c-main.orders/columns/order_id/metadata",
        ]

    def test_push_keboola_table_without_env_vars_returns_500(self, seeded_app):
        """Keboola table without env vars configured should return 500."""
        c = seeded_app["client"]
        token = seeded_app["admin_token"]

        table_id = _register_table(c, token, "kbc_push_table")

        # Should fail with 500 because KBC_STACK_URL and KBC_STORAGE_TOKEN are not set
        resp = c.post(f"/api/admin/metadata/{table_id}/push", headers=_auth(token))
        assert resp.status_code == 500
