from __future__ import annotations

import io
import json
import zipfile

import pytest

from app.api.store import BUNDLE_FORMAT_VERSION, BundleManifest
from src.marketplace_asset_validation import validate_image_file
from tests.remote import _corpus_broken_store as store

PREFIX = "rcqa-offline-"
OWNER = "rcqa-offline-analyst_a@example.com"
USERNAME = "rcqa-offline-analyst_a"


def _variant(kind: str) -> store.BundleVariant:
    return store.bundle_variant(kind, prefix=PREFIX, owner_email=OWNER, owner_username=USERNAME)


def _names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return archive.namelist()


def test_bundle_format_matches_the_server():
    assert store.BUNDLE_FORMAT == BUNDLE_FORMAT_VERSION


def test_valid_bundle_parses_as_the_server_manifest():
    variant = _variant("valid")
    parsed = BundleManifest.model_validate(store.read_manifest(variant.data))
    assert [e.entity_id for e in parsed.entries] == list(variant.entity_ids)
    assert parsed.entry_count == 2
    assert store.entity_dirs(variant.data) == set(variant.entity_ids)
    assert all(e.owner_email == OWNER for e in parsed.entries)


def test_valid_bundle_carries_the_planted_tokens_in_the_plugin_tree():
    variant = _variant("valid")
    with zipfile.ZipFile(io.BytesIO(variant.data)) as archive:
        for entity_id, token in variant.tokens.items():
            skill = [n for n in archive.namelist() if n.startswith(f"entities/{entity_id}/plugin/skills/")]
            text = b"".join(archive.read(n) for n in skill).decode()
            assert token in text
            assert f"entities/{entity_id}/plugin/{store.PLUGIN_JSON}" in archive.namelist()


def test_entity_ids_are_32_hex_and_differ_per_kind():
    ids = {i for kind in store.BUNDLE_KINDS for i in _variant(kind).entity_ids}
    assert len(ids) == 2 * len(store.BUNDLE_KINDS)
    assert all(len(i) == store.ENTITY_ID_LEN and int(i, 16) >= 0 for i in ids)


def test_no_manifest_bundle_has_entities_but_no_manifest():
    variant = _variant("no_manifest")
    assert store.MANIFEST not in _names(variant.data)
    assert store.entity_dirs(variant.data) == set(variant.entity_ids)


def test_manifest_not_json_is_not_json():
    with zipfile.ZipFile(io.BytesIO(_variant("manifest_not_json").data)) as archive:
        raw = archive.read(store.MANIFEST)
    with pytest.raises(ValueError):
        json.loads(raw)


def test_format_2_declares_format_2():
    assert store.read_manifest(_variant("format_2").data)["format"] == 2


def test_entries_dict_holds_a_dict():
    entries = store.read_manifest(_variant("entries_dict").data)["entries"]
    assert isinstance(entries, dict) and set(entries) == set(_variant("entries_dict").entity_ids)


def test_entry_without_id_drops_only_the_second_id():
    entries = store.read_manifest(_variant("entry_without_id").data)["entries"]
    assert entries[0]["entity_id"] == _variant("entry_without_id").entity_ids[0]
    assert "entity_id" not in entries[1]


def test_missing_dir_keeps_entry_a_dir_and_lacks_entry_b_dir():
    variant = _variant("missing_dir")
    first, second = variant.entity_ids
    assert [e["entity_id"] for e in store.read_manifest(variant.data)["entries"]] == [first, second]
    assert store.entity_dirs(variant.data) == {first}
    assert variant.with_dir == (first,)


def test_unknown_owner_uses_an_example_com_address_that_is_not_the_persona():
    entries = store.read_manifest(_variant("unknown_owner").data)["entries"]
    emails = {e["owner_email"] for e in entries}
    assert len(emails) == 1
    email = emails.pop()
    assert email.endswith("@example.com") and email != OWNER


def test_subset_bundle_keeps_only_the_named_entity():
    variant = _variant("valid")
    keep = variant.entity_ids[0]
    subset = store.subset_bundle(variant.data, {keep})
    parsed = BundleManifest.model_validate(store.read_manifest(subset))
    assert [e.entity_id for e in parsed.entries] == [keep]
    assert parsed.entry_count == 1
    assert store.entity_dirs(subset) == {keep}


def test_skill_zip_has_references_with_tokens():
    data = store.skill_zip("rcqa-x", description="d", token="TOK-1", references=2)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = sorted(archive.namelist())
        assert names == ["SKILL.md", "references/ref-1.md", "references/ref-2.md"]
        text = b"".join(archive.read(n) for n in names).decode()
    assert all(t in text for t in store.reference_tokens("TOK-1", 2))
    assert "name: rcqa-x" in text


@pytest.mark.parametrize("kind", store.SKILL_FILE_KINDS)
def test_skill_file_variants(kind):
    name, data = store.skill_file_variant(kind, name="rcqa-x", token="TOK-2")
    assert name == "rcqa-x.skill"
    if kind == "bom":
        assert data.startswith(b"\xef\xbb\xbf---")
    elif kind == "non_utf8":
        with pytest.raises(UnicodeDecodeError):
            data.decode("utf-8")
    elif kind == "missing_description":
        assert b"description:" not in data and b"name: rcqa-x" in data
    else:
        assert zipfile.is_zipfile(io.BytesIO(data))


@pytest.mark.parametrize("kind", ("jpeg_as_png", "svg_as_png", "tiny_webp"))
def test_photo_impostors_fail_the_server_magic_check(kind):
    name, data = store.photo_variant(kind, token="TOK-3")
    assert not validate_image_file(name, data[:16]).ok


def test_png_exact_has_the_exact_size_and_passes_the_magic_check():
    name, data = store.photo_variant("png_exact", token="TOK-4", nbytes=70_000)
    assert len(data) == 70_000
    assert validate_image_file(name, data[:16]).ok


def test_gif_photo_is_a_gif():
    name, data = store.photo_variant("gif", token="TOK-5")
    assert name.endswith(".gif") and data.startswith(b"GIF8")


def test_unknown_kinds_are_refused():
    with pytest.raises(ValueError):
        _variant("nope")
    with pytest.raises(ValueError):
        store.photo_variant("nope", token="t")
    with pytest.raises(ValueError):
        store.skill_file_variant("nope", name="n", token="t")
