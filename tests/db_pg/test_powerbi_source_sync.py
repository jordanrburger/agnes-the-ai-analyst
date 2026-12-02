from pathlib import Path

import pytest

pytestmark = pytest.mark.integration


def headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


class TestPowerBiSourceSync:
    @pytest.fixture(autouse=True)
    def _isolate_server_config(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))

    @pytest.mark.parametrize("adapter", ["powerbi_tmsl", "powerbi_tmdl"])
    def test_powerbi_source_sync_respects_ossie_switch(self, seeded_app_both, adapter):
        c = seeded_app_both["client"]
        h = headers(seeded_app_both)
        fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "powerbi"
        if adapter == "powerbi_tmsl":
            config = {"documents": [(fixtures / "retail_model.bim").read_text(encoding="utf-8")]}
        else:
            root = fixtures / "retail_tmdl"
            config = {
                "files": {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8") for p in root.rglob("*.tmdl")}
            }

        switch_off = {"sections": {"semantic_layer": {"ossie_0_3_enabled": False}}}
        assert c.post("/api/admin/server-config", json=switch_off, headers=h).status_code == 200
        created = c.post(
            "/api/admin/semantic-sources",
            json={"kind": "upload", "name": adapter, "adapter": adapter, "enabled": True, "config": config},
            headers=h,
        )
        assert created.status_code == 201, created.text
        source_url = f"/api/admin/semantic-sources/{created.json()['id']}"
        refused = c.post(f"{source_url}/sync", headers=h)
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["error"] == "feature_disabled"
        assert "semantic_layer.ossie_0_3_enabled" in detail["hint"]

        switch_on = {"sections": {"semantic_layer": {"ossie_0_3_enabled": True}}}
        assert c.post("/api/admin/server-config", json=switch_on, headers=h).status_code == 200
        synced = c.post(f"{source_url}/sync", headers=h)
        assert synced.status_code == 200, synced.text
        assert synced.json()["models_written"] == 1, synced.text
        assert c.delete(source_url, headers=h).status_code == 204

    def test_powerbi_source_sync_import_failure_still_returns_502(self, seeded_app_both):
        c = seeded_app_both["client"]
        h = headers(seeded_app_both)
        switch_on = {"sections": {"semantic_layer": {"ossie_0_3_enabled": True}}}
        assert c.post("/api/admin/server-config", json=switch_on, headers=h).status_code == 200
        created = c.post(
            "/api/admin/semantic-sources",
            json={
                "kind": "upload",
                "name": "invalid Power BI source",
                "adapter": "powerbi_tmsl",
                "config": {"documents": ["not JSON"]},
            },
            headers=h,
        )
        assert created.status_code == 201, created.text
        source_url = f"/api/admin/semantic-sources/{created.json()['id']}"
        failed = c.post(f"{source_url}/sync", headers=h)
        assert failed.status_code == 502, failed.text
        assert c.delete(source_url, headers=h).status_code == 204
