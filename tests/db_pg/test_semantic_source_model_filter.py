from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.integration

_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ossie" / "tpcds_semantic_model.yaml"


def _headers(seeded_app, token="admin_token"):
    return {"Authorization": f"Bearer {seeded_app[token]}"}


def _documents():
    first = _FIXTURE.read_text(encoding="utf-8")
    doc = yaml.safe_load(first)
    doc["semantic_model"][0]["name"] = "retail_finance"
    return [first, yaml.safe_dump(doc, sort_keys=False)]


def _source(c, h, **settings):
    created = c.post(
        "/api/admin/semantic-sources",
        json={"kind": "upload", "name": "filtered", "adapter": "native", "config": {"documents": _documents()}}
        | settings,
        headers=h,
    )
    assert created.status_code == 201, created.text
    return f"/api/admin/semantic-sources/{created.json()['id']}"


def _stored(c, h):
    return {row["slug"]: row for row in c.get("/api/admin/semantic-models", headers=h).json()}


class TestSourceModelFilter:
    @pytest.fixture(autouse=True)
    def _isolate_server_config(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))

    def test_left_out_model_and_dataset_are_removed_and_stay_out(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        url = _source(c, h)
        assert c.post(f"{url}/sync", headers=h).json()["models_written"] == 2

        preview = c.post("/api/admin/semantic-sources/preview", json={"source_id": url.rsplit("/", 1)[1]}, headers=h)
        assert preview.status_code == 200, preview.text
        assert {m["name"]: m["selected"] for m in preview.json()["models"]} == {
            "tpcds_retail_model": True,
            "retail_finance": True,
        }

        saved = c.put(
            url,
            json={
                "exclude_models": ["retail_finance"],
                "exclude_objects": {"tpcds_retail_model": {"datasets": ["date_dim"]}},
            },
            headers=h,
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["config"]["documents"], "the transport config survives a settings-only update"

        report = c.post(f"{url}/sync", headers=h).json()
        assert report["models_skipped"] == ["retail_finance"]
        assert len(report["models_pruned"]) == 1
        stored = _stored(c, h)
        assert set(stored) == {"tpcds_retail_model"}
        model = c.get("/api/admin/semantic-models/tpcds_retail_model", headers=h).json()["document_json"]
        datasets = [d["name"] for d in model["semantic_model"][0]["datasets"]]
        relationships = [r["name"] for r in model["semantic_model"][0]["relationships"]]
        assert "date_dim" not in datasets and "store_sales" in datasets
        assert "store_sales_to_date" not in relationships and "store_sales_to_item" in relationships

        again = c.post(f"{url}/sync", headers=h).json()
        assert again["models_written"] == 0 and again["models_unchanged"] == 1
        assert set(_stored(c, h)) == {"tpcds_retail_model"}
        assert c.delete(url, headers=h).status_code == 204

    def test_left_out_column_takes_its_metrics_out_of_the_registry(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        url = _source(c, h, include_models=["tpcds_retail_model"])
        c.post(f"{url}/sync", headers=h)
        assert (
            c.put(
                url,
                json={"exclude_objects": {"tpcds_retail_model": {"fields": ["store_sales.ss_ext_sales_price"]}}},
                headers=h,
            ).status_code
            == 200
        )
        c.post(f"{url}/sync", headers=h)
        names = {m["name"] for m in c.get("/api/metrics", headers=h).json()["metrics"]}
        assert "total_profit" in names
        assert not names & {"total_sales", "customer_lifetime_value", "sales_by_brand", "store_productivity"}
        assert c.delete(url, headers=h).status_code == 204

    @pytest.mark.parametrize("state_backend", ["pg"], indirect=True)
    def test_a_detached_model_keeps_its_definitions_when_left_out(self, state_backend, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        url = _source(c, h, include_models=["tpcds_retail_model"])
        c.post(f"{url}/sync", headers=h)
        detached = c.post(
            "/api/admin/semantic-models/tpcds_retail_model/detach", json={"confirm_detach": True}, headers=h
        )
        assert detached.status_code == 200, detached.text
        assert c.put(url, json={"exclude_models": ["tpcds_retail_model"]}, headers=h).status_code == 200

        c.post(f"{url}/sync", headers=h)

        assert "tpcds_retail_model" in _stored(c, h)
        assert "total_profit" in {m["name"] for m in c.get("/api/metrics", headers=h).json()["metrics"]}
        assert c.delete(url, headers=h).status_code == 204

    @pytest.mark.parametrize("state_backend", ["pg"], indirect=True)
    @pytest.mark.parametrize(
        ("left_out", "kept"),
        [
            pytest.param("retail_finance", "tpcds_retail_model", id="second-model"),
            pytest.param("tpcds_retail_model", "retail_finance", id="first-model-rekeys-the-file"),
        ],
    )
    def test_a_model_left_out_of_a_multi_model_file_loses_its_definitions_beside_a_detached_model(
        self, state_backend, seeded_app_both, left_out, kept
    ):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        base = yaml.safe_load(_FIXTURE.read_text(encoding="utf-8"))
        finance = {**base["semantic_model"][0], "name": "retail_finance"}
        forecast = {**base["semantic_model"][0], "name": "forecast"}
        documents = [
            yaml.safe_dump({**base, "semantic_model": [base["semantic_model"][0], finance]}, sort_keys=False),
            yaml.safe_dump({**base, "semantic_model": [forecast]}, sort_keys=False),
        ]
        created = c.post(
            "/api/admin/semantic-sources",
            json={"kind": "upload", "name": "multi", "adapter": "native", "config": {"documents": documents}},
            headers=h,
        )
        url = f"/api/admin/semantic-sources/{created.json()['id']}"
        c.post(f"{url}/sync", headers=h)
        assert (
            c.post("/api/admin/semantic-models/forecast/detach", json={"confirm_detach": True}, headers=h).status_code
            == 200
        )
        assert c.put(url, json={"exclude_models": [left_out]}, headers=h).status_code == 200

        c.post(f"{url}/sync", headers=h)

        ids = {m["id"] for m in c.get("/api/metrics", headers=h).json()["metrics"]}
        assert not [i for i in ids if f"/{left_out}/" in i]
        assert [i for i in ids if f"/{kept}/" in i]
        assert kept in _stored(c, h)
        assert [i for i in ids if "/forecast/" in i]
        assert c.delete(url, headers=h).status_code == 204

    @pytest.mark.parametrize("state_backend", ["pg"], indirect=True)
    def test_pruning_a_left_out_model_spares_a_detached_file_of_the_same_name(self, state_backend, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        base = yaml.safe_load(_FIXTURE.read_text(encoding="utf-8"))
        finance = {**base["semantic_model"][0], "name": "retail_finance"}
        documents = [
            yaml.safe_dump({**base, "semantic_model": [base["semantic_model"][0], finance]}, sort_keys=False),
            yaml.safe_dump({**base, "semantic_model": [finance]}, sort_keys=False),
        ]
        created = c.post(
            "/api/admin/semantic-sources",
            json={"kind": "upload", "name": "shared-name", "adapter": "native", "config": {"documents": documents}},
            headers=h,
        )
        url = f"/api/admin/semantic-sources/{created.json()['id']}"
        c.post(f"{url}/sync", headers=h)
        detach = c.post("/api/admin/semantic-models/retail_finance/detach", json={"confirm_detach": True}, headers=h)
        assert detach.status_code == 200, detach.text
        assert c.put(url, json={"exclude_models": ["retail_finance"]}, headers=h).status_code == 200

        c.post(f"{url}/sync", headers=h)

        ids = {m["id"] for m in c.get("/api/metrics", headers=h).json()["metrics"]}
        assert [i for i in ids if "/retail_finance/" in i]
        assert "retail_finance" in _stored(c, h)
        assert c.delete(url, headers=h).status_code == 204

    def test_a_model_with_every_table_left_out_is_not_synced(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        url = _source(c, h)
        c.post(f"{url}/sync", headers=h)
        tables = ["store_sales", "date_dim", "customer", "item", "store"]
        saved = c.put(url, json={"exclude_objects": {"retail_finance": {"datasets": tables}}}, headers=h)
        assert saved.status_code == 200, saved.text

        preview = c.post("/api/admin/semantic-sources/preview", json={"source_id": url.rsplit("/", 1)[1]}, headers=h)
        report = c.post(f"{url}/sync", headers=h).json()

        assert {m["name"]: m["selected"] for m in preview.json()["models"]}["retail_finance"] is False
        assert report["models_skipped"] == ["retail_finance"]
        assert set(_stored(c, h)) == {"tpcds_retail_model"}
        assert c.delete(url, headers=h).status_code == 204

    def test_an_invalid_document_is_not_hidden_by_the_filter(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        url = _source(c, h, include_models=["tpcds_retail_model"])
        c.post(f"{url}/sync", headers=h)
        broken = 'version: "0.2.0.dev0"\nsemantic_model:\n  - name: other\n    datasets: []\n'
        assert c.put(url, json={"config": {"documents": [broken]}}, headers=h).status_code == 200

        report = c.post(f"{url}/sync", headers=h).json()

        assert report["models_skipped"] == []
        assert report["models_pruned"] == []
        assert set(_stored(c, h)) >= {"tpcds_retail_model"}
        assert c.delete(url, headers=h).status_code == 204

    @pytest.mark.parametrize(
        ("body", "status"),
        [
            pytest.param({"sync_interval_hours": 5}, 400, id="interval-not-offered"),
            pytest.param({"exclude_objects": {"m": {"tables": ["x"]}}}, 400, id="unknown-object-kind"),
            pytest.param({"include_models": "m"}, 422, id="include-not-a-list"),
        ],
    )
    def test_bad_settings_are_refused(self, seeded_app_both, body, status):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        url = _source(c, h)
        assert c.put(url, json=body, headers=h).status_code == status
        assert c.delete(url, headers=h).status_code == 204

    def test_preview_is_admin_only(self, seeded_app_both):
        c = seeded_app_both["client"]
        url = _source(c, _headers(seeded_app_both))
        refused = c.post(
            "/api/admin/semantic-sources/preview",
            json={"source_id": url.rsplit("/", 1)[1]},
            headers=_headers(seeded_app_both, "analyst_token"),
        )
        assert refused.status_code == 403
        assert c.delete(url, headers=_headers(seeded_app_both)).status_code == 204

    def test_sweep_skips_a_source_until_it_is_due(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = _headers(seeded_app_both)
        manual = _source(c, h, sync_interval_hours=0)
        daily = _source(c, h, sync_interval_hours=24)

        first = {
            s["id"]: s["status"] for s in c.post("/api/admin/run-semantic-sources-refresh", headers=h).json()["sources"]
        }
        assert first[manual.rsplit("/", 1)[1]] == "skipped_not_due"
        assert first[daily.rsplit("/", 1)[1]] == "ok"

        second = {
            s["id"]: s["status"] for s in c.post("/api/admin/run-semantic-sources-refresh", headers=h).json()["sources"]
        }
        assert second[daily.rsplit("/", 1)[1]] == "skipped_not_due"
        assert c.post(f"{manual}/sync", headers=h).status_code == 200
        for url in (manual, daily):
            assert c.delete(url, headers=h).status_code == 204
