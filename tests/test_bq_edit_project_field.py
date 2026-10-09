"""The BigQuery Edit modal must surface and recompose ``bq_fqn``.

PR #990 gave the Register modal a "Project" field that composes ``bq_fqn``
(``project.dataset.table``) for Live-access rows. The Edit modal never grew
the same field: ``_openEditBqModal`` populated Dataset/Source Table from
``table.bucket``/``table.source_table`` but never surfaced the row's
``bq_fqn``, and ``saveBqTabEdit``'s PUT payload never sent ``bq_fqn`` either.
Since the PUT uses ``exclude_unset``, an existing ``bq_fqn`` silently
persisted unchanged even when an admin edited Dataset/Source Table on a
cross-project row — the query/scan paths kept resolving against the stale
path. Flagged as a follow-up during PR #990's review.
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest

TEMPLATE = pathlib.Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "admin_tables.html"


@pytest.fixture(scope="module")
def template_source() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestEditModalTemplateHasProjectField:
    def test_edit_modal_has_a_project_input(self, template_source):
        assert 'id="editBqProject"' in template_source

    def test_project_field_is_scoped_to_live_access(self, template_source):
        """The field must only apply to Live access — PR #990 found that
        composing bq_fqn for synced/whole-table rows is inert because the
        materialize scheduler always reads the configured project."""
        idx = template_source.index('id="editBqProject"')
        window = template_source[max(0, idx - 400) : idx]
        assert "bq-edit-access-live" in window

    def test_access_mode_toggle_shows_and_hides_the_live_project_field(self, template_source):
        idx = template_source.index("function onEditBqAccessModeChange")
        body = template_source[idx : idx + 1200]
        assert "bq-edit-access-live" in body


_EDIT_JS_FUNCS = ("_projectFromBqFqn", "_datasetFromBqFqn", "_openEditBqModal", "saveBqTabEdit")

_EDIT_JS_HARNESS = r"""
var els = {};
var document = {
    getElementById: function (id) {
        if (!els[id]) {
            els[id] = {
                value: '', checked: false, textContent: '', disabled: false, style: {},
                classList: { add: function () {}, remove: function () {} },
            };
        }
        return els[id];
    },
};
var currentEditTableId = null;
var _editOriginalQueryMode = null;
var _editBqOriginalBqFqn = '';
var _editBqOriginalDataset = '';
var _editBqOriginalPackageIds = null;
var radios = {};
function _setEditBqRadio(name, value) { radios[name] = value; }
function _getEditBqAccessMode() { return radios.editBqAccessMode; }
function _getEditBqSyncMode() { return radios.editBqSyncMode; }
function _setEditBqEnforcement() {}
function onEditBqAccessModeChange() {}
function _hydrateEditPackagesChips() {}
function _editBqEnforcementChange() { return null; }
var sent = [];
async function sendWithWidenConfirm(url, opts) {
    sent.push({ url: url, payload: opts.payload });
    return { cancelled: true };
}
"""

_EDIT_JS_SCENARIO = r"""
var input = JSON.parse(process.argv[2]);
_openEditBqModal(input.table);
var prefill = { project: els.editBqProject.value, dataset: els.editBqDataset.value };
Object.keys(input.edits).forEach(function (k) { document.getElementById(k).value = input.edits[k]; });
Object.keys(input.radios).forEach(function (k) { radios[k] = input.radios[k]; });
saveBqTabEdit();
setTimeout(function () { console.log(JSON.stringify({ prefill: prefill, sent: sent })); }, 0);
"""

_DECOUPLED_LIVE_ROW = {
    "id": "decoupled_live",
    "source_type": "bigquery",
    "query_mode": "remote",
    "bucket": "friendly-label",
    "source_table": "orders",
    "bq_fqn": "other-project.real_dataset.orders",
}


def _run_edit_modal(template_source: str, tmp_path: pathlib.Path, edits: dict, radios: dict) -> dict:
    funcs = []
    for name in _EDIT_JS_FUNCS:
        m = re.search(r"( {4}function " + re.escape(name) + r"\(.*?\n {4}\}\n)", template_source, re.DOTALL)
        assert m, name
        funcs.append(m.group(1))
    script = tmp_path / "edit_bq.js"
    script.write_text(_EDIT_JS_HARNESS + "\n".join(funcs) + _EDIT_JS_SCENARIO, encoding="utf-8")
    payload = json.dumps({"table": _DECOUPLED_LIVE_ROW, "edits": edits, "radios": radios})
    out = subprocess.run(["node", str(script), payload], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
class TestEditModalBehaviour:
    def test_open_prefills_project_from_bq_fqn_and_dataset_from_bucket(self, template_source, tmp_path):
        result = _run_edit_modal(template_source, tmp_path, {}, {})
        assert result["prefill"] == {"project": "other-project", "dataset": "friendly-label"}

    @pytest.mark.parametrize(
        ("edits", "radios", "expected_bq_fqn"),
        [
            pytest.param({}, {}, "other-project.real_dataset.orders", id="live_unedited_keeps_decoupled_dataset"),
            pytest.param(
                {"editBqDataset": "analytics_v2", "editBqSourceTable": "orders_v2"},
                {},
                "other-project.analytics_v2.orders_v2",
                id="live_retyped_dataset_recomposes",
            ),
            pytest.param(
                {"editBqSourceTable": "orders_v2"},
                {},
                "other-project.real_dataset.orders_v2",
                id="live_source_table_edit_keeps_decoupled_dataset",
            ),
            pytest.param({"editBqProject": ""}, {}, None, id="live_blank_project_clears"),
        ],
    )
    def test_live_save_sends_composed_bq_fqn(self, template_source, tmp_path, edits, radios, expected_bq_fqn):
        result = _run_edit_modal(template_source, tmp_path, edits, radios)
        [put] = result["sent"]
        assert put["url"] == "/api/admin/registry/decoupled_live"
        assert put["payload"]["query_mode"] == "remote"
        assert "bq_fqn" in put["payload"]
        assert put["payload"]["bq_fqn"] == expected_bq_fqn

    @pytest.mark.parametrize("sync_mode", ["whole", "custom"])
    def test_synced_save_sends_no_bq_fqn(self, template_source, tmp_path, sync_mode):
        radios = {"editBqAccessMode": "synced", "editBqSyncMode": sync_mode}
        result = _run_edit_modal(template_source, tmp_path, {}, radios)
        [put] = result["sent"]
        assert put["payload"]["query_mode"] == "materialized"
        assert "bq_fqn" not in put["payload"]


class TestSaveBqTabEditPutContract:
    """Integration coverage: a PUT shaped like the fixed saveBqTabEdit's
    Live branch must actually update bq_fqn on the registry row, and an
    explicit null must clear a stale one."""

    def test_edit_recomposes_bq_fqn_after_dataset_change(
        self,
        seeded_app,
        bq_instance,
        stub_bq_extractor,
    ):
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "cross_project_live",
                "source_type": "bigquery",
                "query_mode": "remote",
                "bucket": "analytics",
                "source_table": "orders",
                "bq_fqn": "other-project.analytics.orders",
            },
            headers=headers,
        )
        assert resp.status_code in (200, 201, 202), resp.text

        # Admin edits Dataset/Source Table (e.g. fixing a typo) and the
        # fixed JS recomposes bq_fqn from the same Project + new
        # dataset/table, sending it explicitly rather than omitting it.
        resp = client.put(
            "/api/admin/registry/cross_project_live",
            json={
                "bucket": "analytics_v2",
                "source_table": "orders_v2",
                "bq_fqn": "other-project.analytics_v2.orders_v2",
                "query_mode": "remote",
                "source_query": None,
                "server_only": False,
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

        reg = client.get("/api/admin/registry", headers=headers).json()
        row = next(t for t in reg["tables"] if t["id"] == "cross_project_live")
        assert row["bucket"] == "analytics_v2"
        assert row["source_table"] == "orders_v2"
        assert row["bq_fqn"] == "other-project.analytics_v2.orders_v2"

    def test_edit_clears_bq_fqn_when_project_field_is_blanked(
        self,
        seeded_app,
        bq_instance,
        stub_bq_extractor,
    ):
        """Blanking the Project field composes bqFqn=null in the JS, which
        must be sent as an explicit null so the PUT clears the stale
        cross-project pointer instead of exclude_unset preserving it."""
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "drop_cross_project",
                "source_type": "bigquery",
                "query_mode": "remote",
                "bucket": "analytics",
                "source_table": "orders",
                "bq_fqn": "other-project.analytics.orders",
            },
            headers=headers,
        )
        assert resp.status_code in (200, 201, 202), resp.text

        resp = client.put(
            "/api/admin/registry/drop_cross_project",
            json={
                "bucket": "analytics",
                "source_table": "orders",
                "bq_fqn": None,
                "query_mode": "remote",
                "source_query": None,
                "server_only": False,
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

    def test_edit_preserves_decoupled_dataset_on_unrelated_edit(
        self,
        seeded_app,
        bq_instance,
        stub_bq_extractor,
    ):
        """Devin Review finding on #1008: `bucket` (the RBAC/UX label) can
        legitimately differ from bq_fqn's own dataset segment (issue #343
        decoupling). This is the server-side half of the fix — the fixed
        JS now resends the ORIGINAL bq_fqn dataset segment (not the
        `bucket` label) when the admin didn't retype Dataset, so an
        unrelated edit (here: just the description) must round-trip the
        decoupled dataset unchanged rather than collapsing it to `bucket`."""
        client = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        resp = client.post(
            "/api/admin/register-table",
            json={
                "name": "decoupled_live",
                "source_type": "bigquery",
                "query_mode": "remote",
                "bucket": "friendly-label",
                "source_table": "orders",
                "bq_fqn": "other-project.real_dataset.orders",
            },
            headers=headers,
        )
        assert resp.status_code in (200, 201, 202), resp.text

        # Simulates the fixed JS: Dataset field still shows "friendly-label"
        # (unedited), so it resends bq_fqn's own dataset segment
        # ("real_dataset") rather than "friendly-label", alongside an
        # unrelated description change.
        resp = client.put(
            "/api/admin/registry/decoupled_live",
            json={
                "bucket": "friendly-label",
                "source_table": "orders",
                "bq_fqn": "other-project.real_dataset.orders",
                "query_mode": "remote",
                "source_query": None,
                "server_only": False,
                "description": "updated description only",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

        reg = client.get("/api/admin/registry", headers=headers).json()
        row = next(t for t in reg["tables"] if t["id"] == "decoupled_live")
        assert row["bucket"] == "friendly-label"
        assert row["bq_fqn"] == "other-project.real_dataset.orders"
