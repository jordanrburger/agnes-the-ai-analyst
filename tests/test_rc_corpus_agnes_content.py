from __future__ import annotations

import hashlib
import zipfile

import httpx
import pytest

from tests.remote import _corpus_agnes_content as content
from tests.remote import _purge

PREFIX = "rcqa-t4-unit-"


def _resolve(kind: str, name: str) -> str:
    return f"id-{kind}-{name}"


def _ids(rows: list[dict]) -> list[str]:
    return [r["path"] for r in rows]


def _tree_on_disk(root) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize(
    "entry", content.agnes_entries("agent_profile"), ids=_ids(content.agnes_entries("agent_profile"))
)
def test_agent_payload_matches_server_models(entry):
    from app.api.agents_admin import _MEMORY_WRITE_MODE_VALUES, _SLUG_RE, CreateAgentRequest, UpdateAgentRequest

    create, update = content.agent_payload(entry, prefix=PREFIX, resolve=_resolve)
    CreateAgentRequest(**create)
    UpdateAgentRequest(**update)
    assert "memory_write_mode" not in CreateAgentRequest.model_fields
    assert "memory_write_mode" not in create
    assert update["memory_write_mode"] == entry["memory_write_mode"]
    assert update["memory_write_mode"] in _MEMORY_WRITE_MODE_VALUES
    assert _SLUG_RE.match(create["slug"])
    assert create["slug"] == f"rcqa-t4-unit-{entry['slug']}"
    assert create["name"] == f"rcqa-t4-unit-{entry['name']}"
    assert create["status"] == entry["status"]
    expected = [_resolve(*content.PLACEHOLDER_RE.match(raw).groups()) for raw in entry["knowledge_placeholders"]]
    assert create["knowledge"] == expected
    for token in content.planted_tokens(entry):
        assert token in create["system_prompt"]


def test_agent_knowledge_refs_cover_every_placeholder():
    refs = content.all_knowledge_refs()
    wanted = {
        content.PLACEHOLDER_RE.match(raw).groups()
        for e in content.agnes_entries("agent_profile")
        for raw in e["knowledge_placeholders"]
    }
    assert set(refs) == wanted
    assert len(refs) == len(set(refs))
    assert {kind for kind, _ in refs} <= {"data_package", "collection", "memory_domain"}


def test_agent_knowledge_kinds_are_builder_item_types():
    from app.api.agents_builder_shared import _KNOWLEDGE_ITEM_TYPES

    assert {kind for kind, _ in content.all_knowledge_refs()} <= set(_KNOWLEDGE_ITEM_TYPES)


@pytest.mark.parametrize("entry", content.store_entries(), ids=_ids(content.store_entries()))
def test_store_bundle_zip_is_deterministic_and_prefixed(entry, tmp_path):
    first = content.store_bundle_zip(entry, tmp_path / "a", prefix=PREFIX)
    second = content.store_bundle_zip(entry, tmp_path / "b", prefix=PREFIX)
    assert first.read_bytes() == second.read_bytes()
    assert first.name == f"rcqa-t4-unit-{entry['name']}.zip"
    with zipfile.ZipFile(first) as zf:
        assert sorted(zf.namelist()) == sorted(entry["bundle_files"])
        assert {info.date_time for info in zf.infolist()} == {content.ZIP_DATE}
    assert content.STORE_NAME_RE.match(content.store_name(entry, prefix=PREFIX))


@pytest.mark.parametrize("entry", content.store_entries(), ids=_ids(content.store_entries()))
def test_store_bundle_bakes_to_expected_tree(entry, tmp_path):
    from app.api.store import _bake_plugin_tree, _safe_zip_extract, _validate_and_extract_metadata
    from src.store_guardrails.runner import run_inline_checks

    bundle = content.store_bundle_zip(entry, tmp_path, prefix=PREFIX)
    extracted = tmp_path / "extracted"
    extracted.mkdir()
    with zipfile.ZipFile(bundle) as zf:
        _safe_zip_extract(zf, extracted)
    meta = _validate_and_extract_metadata(entry["entity_type"], extracted)
    assert meta["name"] == entry["name"]
    name = content.store_name(entry, prefix=PREFIX)
    suffixed = f"{name}-by-analyst"
    plugin_dir = tmp_path / "plugin"
    _bake_plugin_tree(
        type_=entry["entity_type"],
        extracted_root=extracted,
        plugin_dir=plugin_dir,
        final_name=name,
        suffixed=suffixed,
        description=meta["description"],
    )
    baked = _tree_on_disk(plugin_dir)
    expected = content.expected_plugin_tree(entry, suffixed)
    assert set(baked) == set(expected)
    for path, digest in expected.items():
        if digest is not None:
            assert hashlib.sha256(baked[path]).hexdigest() == digest, path
    text = "\n".join(data.decode("utf-8") for data in baked.values())
    for token in content.planted_tokens(entry):
        assert token in text, token
    assert run_inline_checks(plugin_dir, type_=entry["entity_type"], description=meta["description"]).passed


def test_store_skill_file_passes_skill_intake(tmp_path):
    from app.api.store import _parse_frontmatter

    entry = content.agnes_entry("store_skill")
    path = content.store_skill_file(entry, tmp_path, prefix=PREFIX)
    assert path.suffix == ".skill"
    assert path.stat().st_size <= 1024 * 1024
    fm = _parse_frontmatter(path.read_text(encoding="utf-8"))
    assert fm["name"] == entry["name"]
    assert fm["description"] == entry["description"]


def test_store_skill_file_refuses_other_types(tmp_path):
    with pytest.raises(ValueError):
        content.store_skill_file(content.agnes_entry("store_agent"), tmp_path, prefix=PREFIX)


def test_store_docs_cover_every_allowed_doc_type(tmp_path):
    from src.marketplace_asset_validation import validate_doc_file, validate_image_file

    docs = content.store_doc_files(tmp_path)
    assert sorted(p.suffix for p in docs) == [".md", ".pdf", ".txt"]
    for doc in docs:
        assert validate_doc_file(doc.name, doc.read_bytes()[:8]).ok, doc.name
    photo = content.corpus_path(content.PHOTO_ASSET)
    assert validate_image_file(photo.name, photo.read_bytes()[:16]).ok


@pytest.mark.parametrize(
    "prefix", ["rcqa-t4-120000-", "RCQA T4 120000", "rcqa--t4__x-"], ids=["plain", "spaces", "doubled"]
)
def test_prefixed_slug_is_lowercase_hyphen_only(prefix):
    slug = content.prefixed_slug(prefix, "kestrel-report")
    assert content.DESIGN_SLUG_RE.match(slug)
    assert "--" not in slug
    assert slug == slug.lower()


def test_prefixed_slug_refuses_empty_prefix():
    with pytest.raises(ValueError):
        content.prefixed_slug("---", "x")


@pytest.mark.parametrize(
    "entry", content.agnes_entries("design_system"), ids=_ids(content.agnes_entries("design_system"))
)
def test_design_system_payload_validates(entry):
    from app.api.design_systems import BundleSubmit, DesignSystemCreate
    from app.instance_config import artifacts_limits
    from src.artifacts.designs import DesignLimits, validate_bundle

    create, bundle = content.design_system_payload(entry, prefix=PREFIX)
    DesignSystemCreate(**create)
    BundleSubmit(bundle=bundle)
    assert len(create["slug"]) <= entry["slug_max_len"]
    assert create["slug"] == f"rcqa-t4-unit-{entry['slug']}"
    normalized, warnings = validate_bundle(
        bundle, limits=DesignLimits.from_config(artifacts_limits()["design_systems"])
    )
    assert warnings == []
    assert [c["name"] for c in normalized["components"]] == entry["components"]


def test_design_system_payload_refuses_a_slug_over_the_cap():
    entry = content.agnes_entry("design_system")
    with pytest.raises(ValueError):
        content.design_system_payload(entry, prefix="rcqa-" + "x" * 30 + "-")


@pytest.mark.parametrize("entry", content.agnes_entries("artifact"), ids=_ids(content.agnes_entries("artifact")))
def test_artifact_payload_validates(entry):
    from app.api.artifacts import ArtifactCreate, VersionSubmit

    payload = content.artifact_payload(entry, prefix=PREFIX)
    model = ArtifactCreate(**payload)
    field = content.artifact_field(entry)
    assert model.content()[field] == content.corpus_path(entry["path"]).read_text(encoding="utf-8")
    assert payload["title"] == f"rcqa-t4-unit-{entry['title']}"
    revised = content.revised_text(entry, payload[field], "RCQA-REV-1")
    assert "RCQA-REV-1" in revised
    VersionSubmit(base_version=1, **{field: revised})
    for token in content.planted_tokens(entry):
        assert token in revised


def test_entity_bundle_files_splits_plugin_and_assets(tmp_path):
    members = {
        "manifest.json": b"{}",
        "entities/abc/plugin/.claude-plugin/plugin.json": b"{}",
        "entities/abc/assets/photo.png": b"png",
        "entities/abc/assets/docs/guide.md": b"md",
        "entities/other/plugin/x": b"x",
    }
    path = content.zip_bytes_to(tmp_path / "b.zip", members)
    plugin, assets = content.entity_bundle_files(content.zip_listing(path.read_bytes()), "abc")
    assert plugin == {".claude-plugin/plugin.json": b"{}"}
    assert assets == {"photo.png": b"png", "docs/guide.md": b"md"}


def test_design_system_variants_get_distinct_valid_slugs():
    entry = content.agnes_entry("design_system")
    slugs = {content.design_system_payload(entry, prefix=PREFIX, variant=v)[0]["slug"] for v in ("fork", "bind")}
    assert slugs == {f"rcqa-t4-unit-fork-{entry['slug']}", f"rcqa-t4-unit-bind-{entry['slug']}"}
    assert all(content.DESIGN_SLUG_RE.match(slug) for slug in slugs)


def test_content_names_carry_the_prefix_the_purge_finds():
    names = [content.store_name(e, prefix=PREFIX) for e in content.store_entries()]
    names += [
        content.agent_payload(e, prefix=PREFIX, resolve=_resolve)[0]["slug"]
        for e in content.agnes_entries("agent_profile")
    ]
    names += [content.design_system_payload(content.agnes_entry("design_system"), prefix=PREFIX)[0]["slug"]]
    names += [content.artifact_payload(e, prefix=PREFIX)["title"] for e in content.agnes_entries("artifact")]
    missed = [n for n in names if not _purge._prefixed(PREFIX, n)]
    assert not missed, f"the orphan purge would not find {missed[:3]}"


def test_poll_stops_at_the_deadline():
    calls = []
    assert content.poll(lambda: calls.append(1), timeout_s=0.05, interval_s=0.01) is None
    assert len(calls) >= 2
    assert content.poll(lambda: "done", timeout_s=1, interval_s=1) == "done"


@pytest.mark.parametrize(
    ("status", "body", "unavailable"),
    [
        (503, {"detail": {"code": "chat_disabled"}}, True),
        (501, None, True),
        (404, {"detail": "Not Found"}, True),
        (404, {"detail": {"code": "agent_not_found"}}, False),
        (409, {"detail": {"code": "idempotency_key_in_flight"}}, False),
        (409, {"detail": {"code": "idempotency_key_reuse"}}, False),
        (500, None, False),
    ],
)
def test_agent_run_skips_only_when_runs_are_unavailable(status, body, unavailable):
    from tests.remote import test_content_agents as agents

    response = httpx.Response(status) if body is None else httpx.Response(status, json=body)
    assert agents._run_unavailable(response) is unavailable


class _Config:
    store_review_s = 0.0
    poll_interval_s = 0.0


def _review_ending(monkeypatch, state: str) -> None:
    from tests.remote import test_content_store as store

    monkeypatch.setattr(store, "_submission_state", lambda client, entity_id: state)
    store._require_approved(None, "e1", _Config(), "v1")


def test_store_review_approval_lets_the_lifecycle_checks_run(monkeypatch):
    _review_ending(monkeypatch, "approved")


@pytest.mark.parametrize("state", ["pending_llm", "review_error"])
def test_store_review_that_could_not_finish_skips(monkeypatch, state):
    with pytest.raises(pytest.skip.Exception):
        _review_ending(monkeypatch, state)


@pytest.mark.parametrize("state", ["blocked_inline", "blocked_llm", "unpublished"])
def test_store_review_rejecting_corpus_content_fails(monkeypatch, state):
    with pytest.raises(AssertionError, match=state):
        _review_ending(monkeypatch, state)
