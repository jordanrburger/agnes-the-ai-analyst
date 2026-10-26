from __future__ import annotations

import copy

import pytest

from src.semantic import scope_projection
from src.semantic.addresses import parse_address, read_text, text_hash
from tests.db_pg.test_semantic_annotations_pg import _repo
from tests.test_semantic_addresses import DOC, MODEL_ID

pytestmark = [pytest.mark.pg, pytest.mark.pg_only]


def _create(repo, path, *, op="replace_text", text="x", base_hash="h0", model_id=MODEL_ID):
    return repo.create(
        model_id=model_id,
        model_source="git",
        model_source_ref="repo-a",
        model_slug=model_id.rsplit("/", 1)[-1],
        address=f"{model_id}#{path}",
        upstream_id=None,
        op=op,
        text=text,
        base_text="",
        base_hash=base_hash,
        proposal_id=None,
        created_by="u1",
    )


def _hash_at(path):
    return text_hash(read_text(DOC, parse_address(f"{MODEL_ID}#{path}")))


def test_reconcile_moves_statuses_in_the_table(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    audits: list[dict] = []
    monkeypatch.setattr(scope_projection, "_annotations_repo", lambda: repo)
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: True)
    monkeypatch.setattr(scope_projection, "log_safe", lambda **kw: audits.append(kw))
    served = _create(repo, "dataset:orders/description", text="New", base_hash=_hash_at("dataset:orders/description"))
    stale = _create(repo, "model/description", base_hash="stale")
    gone = _create(repo, "metric:revenue/ai_context", op="append_caveat")
    assert repo.set_status(gone["id"], status="suspended", reason="base_changed")
    with repo._engine.begin() as conn:
        conn.execute(
            repo._table.update()
            .where(repo._table.c.id == gone["id"])
            .values(address=f"{MODEL_ID}#metric:lost/ai_context")
        )

    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)

    assert doc["semantic_model"][0]["datasets"][0]["description"] == "New"
    assert doc["semantic_model"][0]["description"] == "Retail model"
    assert repo.get(served["id"])["status"] == "active"
    assert (repo.get(stale["id"])["status"], repo.get(stale["id"])["status_reason"]) == ("suspended", "base_changed")
    assert (repo.get(gone["id"])["status"], repo.get(gone["id"])["status_reason"]) == ("orphaned", "address_not_found")
    assert sorted(a["action"] for a in audits) == ["semantic_annotation.orphan", "semantic_annotation.suspend"]


def test_orphan_pruned_reads_the_scope_from_the_table(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    monkeypatch.setattr(scope_projection, "_annotations_repo", lambda: repo)
    monkeypatch.setattr(scope_projection, "log_safe", lambda **kw: None)
    monkeypatch.setattr(scope_projection, "_present_model_ids", lambda source, ref: {MODEL_ID})
    kept = _create(repo, "dataset:orders/description")
    gone = _create(repo, "dataset:orders/description", model_id="git/repo-a/gone")

    assert scope_projection.orphan_pruned("git", "repo-a") == 0
    assert repo.get(gone["id"])["model_missing_since"] is not None
    assert scope_projection.orphan_pruned("git", "repo-a") == 1
    assert repo.get(kept["id"])["status"] == "active"
    assert (repo.get(gone["id"])["status"], repo.get(gone["id"])["status_reason"]) == ("orphaned", "model_removed")
    assert scope_projection.orphan_pruned("git", "repo-b") == 0


@pytest.fixture
def pg_state(state_backend, tmp_path, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)
    yield


def _doc(slug):
    return (
        "version: '0.2.0.dev0'\n"
        "semantic_model:\n"
        f"  - name: {slug}\n"
        "    description: Model\n"
        "    datasets:\n"
        "      - name: orders\n"
        "        source: db.public.orders\n"
    )


def _annotate(model_id, ref):
    from src.repositories import semantic_annotations_repo

    return semantic_annotations_repo().create(
        model_id=model_id,
        model_source="git",
        model_source_ref=ref,
        model_slug=model_id.rsplit("/", 1)[-1],
        address=f"{model_id}#model/description",
        upstream_id=None,
        op="replace_text",
        text="Better",
        base_text="Model",
        base_hash=text_hash("Model"),
        proposal_id=None,
        created_by="u1",
    )


@pytest.mark.parametrize("ref", ["repo-a", None])
def test_a_model_missing_for_two_syncs_orphans_its_annotations(pg_state, ref):
    from src.repositories import semantic_annotations_repo
    from src.semantic.importer import import_documents

    source = {"source": "git", "source_ref": ref}
    import_documents(source, [_doc("alpha"), _doc("beta")])
    scope = ref or "_"
    alpha = _annotate(f"git/{scope}/alpha", ref)
    beta = _annotate(f"git/{scope}/beta", ref)
    repo = semantic_annotations_repo()

    import_documents(source, [_doc("alpha")])
    first = repo.get(beta["id"])
    assert first["status"] == "active"
    assert first["model_missing_since"] is not None
    assert repo.get(alpha["id"])["model_missing_since"] is None

    import_documents(source, [_doc("alpha")])
    second = repo.get(beta["id"])
    assert (second["status"], second["status_reason"]) == ("orphaned", "model_removed")
    assert repo.get(alpha["id"])["status"] == "active"

    import_documents(source, [_doc("alpha"), _doc("beta")])
    assert repo.get(beta["id"])["status"] == "orphaned"
    assert repo.live_by_model([f"git/{scope}/beta"], statuses=("active", "suspended")) == {}


@pytest.mark.parametrize("ref", ["repo-a", None])
def test_a_model_that_comes_back_keeps_its_annotations(pg_state, ref):
    from src.repositories import semantic_annotations_repo, semantic_model_repo
    from src.semantic.importer import import_documents

    source = {"source": "git", "source_ref": ref}
    import_documents(source, [_doc("alpha"), _doc("beta")])
    scope = ref or "_"
    beta = _annotate(f"git/{scope}/beta", ref)
    repo = semantic_annotations_repo()

    import_documents(source, [_doc("alpha")])
    assert repo.get(beta["id"])["model_missing_since"] is not None

    import_documents(source, [_doc("alpha"), _doc("beta")])
    back = repo.get(beta["id"])
    assert back["status"] == "active"
    assert back["model_missing_since"] is None
    stored = semantic_model_repo().get(f"git/{scope}/beta")
    assert stored is not None
