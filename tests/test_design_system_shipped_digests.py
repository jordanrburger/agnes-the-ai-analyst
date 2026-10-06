from __future__ import annotations

from app.api.design_systems import (
    SHIPPED_DIGESTS_FILE,
    EXAMPLE_DESIGN_SYSTEMS_DIR,
    _limits,
    bundle_digest,
    load_example_design_systems,
    load_shipped_digests,
)
from src.artifacts.designs import validate_bundle


def test_the_digest_list_lives_outside_the_examples_directory():
    assert EXAMPLE_DESIGN_SYSTEMS_DIR not in SHIPPED_DIGESTS_FILE.parents
    assert SHIPPED_DIGESTS_FILE.is_file()


def test_every_shipped_starter_is_in_the_digest_list():
    shipped = load_shipped_digests()
    for example in load_example_design_systems():
        bundle, _ = validate_bundle(example["bundle"], limits=_limits())
        assert bundle_digest(bundle) in shipped.get(example["slug"], []), (
            f"{example['slug']} changed: append its new digest to {SHIPPED_DIGESTS_FILE.name}, never remove one"
        )
