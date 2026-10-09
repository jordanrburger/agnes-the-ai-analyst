import copy
from unittest.mock import MagicMock, patch

from src.semantic import scope_projection
from src.semantic.addresses import parse_address, read_text, text_hash
from tests.test_semantic_addresses import DOC, MODEL_ID


class FakeRepo:
    def __init__(self, rows):
        self.rows = rows
        self.status: dict[str, tuple[str, str | None]] = {}

    def _current(self, row):
        return self.status.get(row["id"], (row["status"],))[0]

    def live_by_model(self, model_ids, *, statuses=("active",)):
        out = {}
        for row in self.rows:
            if row["model_id"] in model_ids and self._current(row) in statuses:
                out.setdefault(row["model_id"], []).append(row)
        return out

    def set_status(self, annotation_id, *, status, reason=None, conn=None):
        self.status[annotation_id] = (status, reason)
        return True

    def live_for_scope(self, source, source_ref):
        return [dict(r) for r in self.rows if self._current(r) in ("active", "suspended")]

    def mark_model_missing(self, annotation_ids):
        for row in self.rows:
            if row["id"] in annotation_ids and row.get("model_missing_since") is None:
                row["model_missing_since"] = "now"
        return len(annotation_ids)

    def clear_model_missing(self, annotation_ids):
        for row in self.rows:
            if row["id"] in annotation_ids:
                row["model_missing_since"] = None
        return len(annotation_ids)


def _ann(id_, path, op, text, base_hash, status="active"):
    return {
        "id": id_,
        "model_id": MODEL_ID,
        "address": f"{MODEL_ID}#{path}",
        "op": op,
        "text": text,
        "base_hash": base_hash,
        "status": status,
        "proposal_id": None,
    }


def _hash_at(path):
    return text_hash(read_text(DOC, parse_address(f"{MODEL_ID}#{path}")))


def _install(monkeypatch, rows, audits):
    repo = FakeRepo(rows)
    monkeypatch.setattr(scope_projection, "_annotations_repo", lambda: repo)
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: True)
    monkeypatch.setattr(scope_projection, "log_safe", lambda **kw: audits.append(kw))
    return repo


def test_unchanged_base_is_applied(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/description"
    _install(monkeypatch, [_ann("a1", path, "replace_text", "New", _hash_at(path))], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc["semantic_model"][0]["datasets"][0]["description"] == "New"
    assert audits == []


def test_model_level_annotation_is_applied(monkeypatch):
    audits: list[dict] = []
    path = "model/description"
    _install(monkeypatch, [_ann("a1", path, "replace_text", "Better", _hash_at(path))], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc["semantic_model"][0]["description"] == "Better"


def test_changed_base_suspends_and_is_not_applied(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/ai_context"
    repo = _install(monkeypatch, [_ann("a1", path, "append_caveat", "Caveat", "stale")], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert "Caveat" not in str(doc["semantic_model"][0]["datasets"][0]["ai_context"])
    assert repo.status["a1"] == ("suspended", "base_changed")
    assert audits[0]["action"] == "semantic_annotation.suspend"
    assert audits[0]["resource"] == "semantic_annotation:a1"


def test_missing_address_orphans_and_is_not_applied(monkeypatch):
    audits: list[dict] = []
    repo = _install(monkeypatch, [_ann("a1", "dataset:gone/description", "replace_text", "x", "h")], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc == DOC
    assert repo.status["a1"] == ("orphaned", "address_not_found")
    assert audits[0]["action"] == "semantic_annotation.orphan"


def test_missing_address_orphans_while_the_rest_is_still_served(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/description"
    repo = _install(
        monkeypatch,
        [
            _ann("a1", "dataset:gone/description", "replace_text", "x", "h"),
            _ann("a2", path, "replace_text", "New", _hash_at(path)),
        ],
        audits,
    )
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc["semantic_model"][0]["datasets"][0]["description"] == "New"
    assert repo.status == {"a1": ("orphaned", "address_not_found")}


def test_a_suspended_annotation_whose_object_disappears_is_orphaned(monkeypatch):
    audits: list[dict] = []
    repo = _install(
        monkeypatch, [_ann("a1", "dataset:gone/description", "replace_text", "x", "h", status="suspended")], audits
    )
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc == DOC
    assert repo.status == {"a1": ("orphaned", "address_not_found")}
    assert audits[0]["action"] == "semantic_annotation.orphan"


def test_a_suspended_annotation_is_neither_served_nor_moved_again(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/description"
    repo = _install(
        monkeypatch,
        [
            _ann("a1", path, "replace_text", "New", _hash_at(path), status="suspended"),
            _ann("a2", "dataset:orders/ai_context", "append_caveat", "Caveat", "stale", status="suspended"),
        ],
        audits,
    )
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc == DOC
    assert repo.status == {}
    assert audits == []


def test_without_reconcile_nothing_changes_status(monkeypatch):
    audits: list[dict] = []
    repo = _install(monkeypatch, [_ann("a1", "dataset:gone/description", "replace_text", "x", "h")], audits)
    scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=False)
    assert repo.status == {}


def test_switch_off_projects_the_source_but_still_reconciles(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/description"
    repo = _install(
        monkeypatch,
        [
            _ann("a1", path, "replace_text", "New", _hash_at(path)),
            _ann("a2", "dataset:gone/description", "replace_text", "x", "h"),
        ],
        audits,
    )
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: False)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, DOC)], reconcile=True)
    assert doc is DOC
    assert repo.status == {"a2": ("orphaned", "address_not_found")}


def test_switch_off_without_reconcile_reads_nothing(monkeypatch):
    audits: list[dict] = []
    _install(monkeypatch, [], audits)
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: False)
    monkeypatch.setattr(scope_projection, "_annotations_repo", lambda: (_ for _ in ()).throw(AssertionError))
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, DOC)], reconcile=False)
    assert doc is DOC


def test_no_postgres_backend_returns_the_documents(monkeypatch):
    monkeypatch.setattr(scope_projection, "_annotations_repo", lambda: None)
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: True)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, DOC)], reconcile=True)
    assert doc is DOC
    assert scope_projection.orphan_pruned("git", "repo-a") == 0


def test_annotations_of_a_pruned_model_are_orphaned(monkeypatch):
    audits: list[dict] = []
    gone = {**_ann("a2", "dataset:orders/description", "replace_text", "x", "h"), "model_id": "git/repo-a/gone"}
    repo = _install(monkeypatch, [_ann("a1", "dataset:orders/description", "replace_text", "x", "h"), gone], audits)
    monkeypatch.setattr(scope_projection, "_present_model_ids", lambda source, source_ref: {MODEL_ID})
    assert scope_projection.orphan_pruned("git", "repo-a") == 0
    assert repo.status == {}
    assert gone["model_missing_since"] is not None
    assert audits == []
    assert scope_projection.orphan_pruned("git", "repo-a") == 1
    assert repo.status == {"a2": ("orphaned", "model_removed")}
    assert [a["action"] for a in audits] == ["semantic_annotation.orphan"]
    assert repo.live_by_model(["git/repo-a/gone"], statuses=("active", "suspended")) == {}


def test_a_model_that_comes_back_clears_the_mark(monkeypatch):
    audits: list[dict] = []
    row = _ann("a1", "dataset:orders/description", "replace_text", "x", "h")
    repo = _install(monkeypatch, [row], audits)
    present: set[str] = set()
    monkeypatch.setattr(scope_projection, "_present_model_ids", lambda source, source_ref: present)
    assert scope_projection.orphan_pruned("git", "repo-a") == 0
    assert row["model_missing_since"] is not None
    present.add(MODEL_ID)
    assert scope_projection.orphan_pruned("git", "repo-a") == 0
    assert row["model_missing_since"] is None
    assert repo.status == {}


def test_a_sync_with_an_invalid_document_orphans_nothing(monkeypatch, e2e_env):
    import yaml

    from src.semantic import importer

    calls: list = []
    monkeypatch.setattr(importer, "orphan_pruned", lambda source, source_ref: calls.append((source, source_ref)) or 0)
    report = importer.import_documents(
        {"source": "git", "source_ref": "repo-a"},
        [yaml.safe_dump(DOC, sort_keys=False), "semantic_model: not-a-list"],
    )
    assert report.invalid
    assert calls == []
    importer.import_documents({"source": "git", "source_ref": "repo-a"}, [yaml.safe_dump(DOC, sort_keys=False)])
    assert calls == [("git", "repo-a")]


def test_importer_projects_effective_documents(monkeypatch, e2e_env):
    import yaml

    from src.semantic import importer

    seen: list = []
    monkeypatch.setattr(
        importer,
        "effective_scope_documents",
        lambda pairs, *, reconcile: seen.append((pairs, reconcile)) or [d for _, d in pairs],
    )
    importer.import_documents({"source": "git", "source_ref": "repo-a"}, [yaml.safe_dump(DOC, sort_keys=False)])
    assert seen and seen[0][1] is True
    assert seen[0][0][0][0] == "git/repo-a/retail"


def test_importer_projects_what_the_annotations_say(monkeypatch, e2e_env):
    import yaml

    from src.semantic import importer

    monkeypatch.setattr(
        importer,
        "effective_scope_documents",
        lambda pairs, *, reconcile: [
            {"semantic_model": [{**d["semantic_model"][0], "description": "Annotated"}]} for _, d in pairs
        ],
    )
    captured: list = []
    real = importer.project_document
    monkeypatch.setattr(
        importer, "project_document", lambda merged, **kw: captured.append(merged) or real(merged, **kw)
    )
    importer.import_documents({"source": "git", "source_ref": "repo-a"}, [yaml.safe_dump(DOC, sort_keys=False)])
    assert captured[0]["semantic_model"][0]["description"] == "Annotated"


def test_project_source_scope_projects_the_stored_valid_models(e2e_env):
    import yaml

    from src.semantic import importer

    assert scope_projection.project_source_scope("git", "repo-a") is None
    importer.import_documents({"source": "git", "source_ref": "repo-a"}, [yaml.safe_dump(DOC, sort_keys=False)])
    report = scope_projection.project_source_scope("git", "repo-a")
    assert report is not None
    assert report.metrics_written == 1


def _run_keboola_sync(validate=None):
    from connectors.keboola.semantic_layer import sync_semantic_layer
    from tests.test_keboola_semantic_layer_sync import (
        _dataset_item,
        _metric_item,
        _model_item,
        _multi_model_metastore,
        _register_keboola_table,
    )

    _register_keboola_table("in.c-example_source", "orders", "crm_orders")
    models = [_model_item("model-1", "core"), _model_item("model-2", "shared")]
    per_model = {
        uuid: {
            "semantic-dataset": [_dataset_item(model_uuid=uuid)],
            "semantic-metric": [_metric_item(f"m_{uuid}", "COUNT(*)", "in.c-example_source.orders", uuid)],
        }
        for uuid in ("model-1", "model-2")
    }
    fake_storage = MagicMock()
    fake_storage.verify_token.return_value = {"isMasterToken": True}
    with (
        patch("connectors.keboola.storage_api.KeboolaStorageClient", return_value=fake_storage),
        patch(
            "connectors.keboola.metastore_client.MetastoreClient",
            return_value=_multi_model_metastore(models, per_model),
        ),
    ):
        if validate is None:
            return sync_semantic_layer(keboola_url="https://connection.keboola.com", keboola_token="master-tok")
        with patch("src.semantic.document_validation.validate_document", side_effect=validate):
            return sync_semantic_layer(keboola_url="https://connection.keboola.com", keboola_token="master-tok")


def test_keboola_sync_reconciles_and_orphans_pruned_models(monkeypatch, e2e_env):
    seen: list = []
    calls: list = []
    monkeypatch.setattr(
        scope_projection,
        "effective_scope_documents",
        lambda pairs, *, reconcile: seen.append((list(pairs), reconcile)) or [d for _, d in pairs],
    )
    monkeypatch.setattr(scope_projection, "orphan_pruned", lambda source, ref: calls.append((source, ref)) or 0)
    result = _run_keboola_sync()
    assert result["status"] == "ok"
    assert calls == [("keboola_metastore", None)]
    assert seen[0][1] is True
    assert sorted(model_id for model_id, _ in seen[0][0]) == [
        "keboola_metastore/_/core",
        "keboola_metastore/_/shared",
    ]


def test_keboola_partial_composition_orphans_nothing(monkeypatch, e2e_env):
    from src.semantic import document_validation

    calls: list = []
    monkeypatch.setattr(scope_projection, "orphan_pruned", lambda source, ref: calls.append((source, ref)) or 0)
    real_validate = document_validation.validate_document

    def _fail_shared_model(text):
        if "name: shared" in text:
            return document_validation.ValidationResult(ok=False, errors=["forced failure for test"])
        return real_validate(text)

    result = _run_keboola_sync(validate=_fail_shared_model)
    assert result["status"] == "ok"
    assert calls == []


def test_keboola_projection_uses_effective_documents(monkeypatch, e2e_env):
    from src.repositories import metric_repo

    def _annotated(pairs, *, reconcile):
        out = []
        for _, document in pairs:
            document = copy.deepcopy(document)
            for model in document["semantic_model"]:
                for metric in model.get("metrics") or []:
                    metric["description"] = "Annotated"
            out.append(document)
        return out

    monkeypatch.setattr(scope_projection, "effective_scope_documents", _annotated)
    _run_keboola_sync()
    assert metric_repo().get("keboola_metastore/_/model-1/m_model-1")["description"] == "Annotated"


def test_keboola_empty_composition_orphans_nothing(monkeypatch, e2e_env):
    from connectors.keboola import semantic_ossie

    calls: list = []
    monkeypatch.setattr(scope_projection, "orphan_pruned", lambda source, ref: calls.append((source, ref)) or 0)
    monkeypatch.setattr(semantic_ossie.KeboolaMetastoreAdapter, "extract", lambda self, config: [])
    result = _run_keboola_sync()
    assert result["status"] == "ok"
    assert calls == []


def test_glossary_annotations_are_reconciled_but_never_projected(monkeypatch):
    audits: list[dict] = []
    glossary = "glossary:Order/definition"
    description = "dataset:orders/description"
    _install(
        monkeypatch,
        [
            _ann("g1", glossary, "replace_text", "Corrected definition", _hash_at(glossary)),
            _ann("d1", description, "replace_text", "New", _hash_at(description)),
        ],
        audits,
    )
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc["semantic_model"][0]["datasets"][0]["description"] == "New"
    assert "Corrected definition" not in str(doc)
    assert read_text(doc, parse_address(f"{MODEL_ID}#{glossary}")) == "Old"
