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


def test_the_showcase_carries_no_content_system_and_a_title():
    showcase = examples.shipped_examples()[-1]
    assert showcase.content_system is None
    assert showcase.markdown_source is None
    assert showcase.title.startswith("Pilot a daily data-freshness alert")


def test_title_is_the_markdown_h1_and_the_digest_follows_the_content():
    first = examples.shipped_examples()[0]
    assert first.markdown_source.splitlines()[0] == f"# {first.title}"
    changed = examples.ShippedExample(
        slug=first.slug,
        title=first.title,
        html=first.html + " ",
        markdown_source=first.markdown_source,
        content_system=first.content_system,
    )
    assert changed.digest != first.digest
