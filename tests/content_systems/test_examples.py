from __future__ import annotations

from src.content_systems import examples, resolve, starters


def test_every_document_type_has_one_example_and_the_showcase_is_last():
    shipped = examples.shipped_examples()
    structure_slugs = sorted(
        e["slug"] for e in starters.manifest()["starters"] if starters.example_markdown(e["slug"]) is not None
    )
    assert len(structure_slugs) == 9
    assert sorted(e.slug for e in shipped[:-1]) == structure_slugs
    assert shipped[-1].slug == examples.SHOWCASE_SLUG


def test_each_type_example_pins_the_starter_version_it_was_written_for():
    for example in examples.shipped_examples()[:-1]:
        assert example.content_system is not None
        assert example.content_system.startswith(f"agnes/{example.slug}@")
        assert f"`{example.content_system}`" in example.markdown_source
        found = resolve.resolve(example.content_system, "someone")
        assert found.content_kind == "structure"
