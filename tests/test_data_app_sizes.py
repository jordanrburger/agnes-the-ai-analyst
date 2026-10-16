from __future__ import annotations

import pytest

from src.data_apps import sizes
from src.data_apps.spec import build_container_spec

DEFAULTS = {"runtime_image": "registry.example/data-app:1"}


def _row(**overrides):
    base = {
        "id": "app_abc",
        "slug": "sales",
        "repo_mode": "internal",
        "repo_url": "",
        "repo_branch": "main",
        "runtime_tag": "",
        "env": "{}",
        "sleep_mode": "recreate",
    }
    base.update(overrides)
    return base


def test_classes_are_ordered_smallest_to_largest():
    assert list(sizes.SIZES) == ["xsmall", "small", "medium", "large"]


def test_class_values():
    assert sizes.SIZES["xsmall"] == sizes.AppSize("512m", 0.5)
    assert sizes.SIZES["small"] == sizes.AppSize("1g", 1.0)
    assert sizes.SIZES["medium"] == sizes.AppSize("2g", 2.0)
    assert sizes.SIZES["large"] == sizes.AppSize("4g", 4.0)


def test_default_is_small():
    assert sizes.DEFAULT_SIZE == "small"


def test_is_valid():
    assert sizes.is_valid("medium")
    assert not sizes.is_valid("huge")
    assert not sizes.is_valid("")


def test_unsized_row_resolves_to_default_class():
    name, size = sizes.resolve(_row())
    assert name == "small"
    assert size == sizes.SIZES["small"]


@pytest.mark.parametrize("name", ["xsmall", "small", "medium", "large"])
def test_stored_size_wins(name):
    resolved_name, size = sizes.resolve(_row(size=name, mem_limit="9g", cpu_limit="8"))
    assert resolved_name == name
    assert size == sizes.SIZES[name]


def test_unknown_stored_size_is_ignored():
    name, size = sizes.resolve(_row(size="gigantic"))
    assert name == "small"


def test_legacy_limits_resolve_to_custom():
    name, size = sizes.resolve(_row(mem_limit="3g", cpu_limit="1.5"))
    assert name == "custom"
    assert size == sizes.AppSize("3g", 1.5)


def test_legacy_memory_only_keeps_default_cpus():
    name, size = sizes.resolve(_row(mem_limit="3g", cpu_limit=""))
    assert name == "custom"
    assert size == sizes.AppSize("3g", 1.0)


def test_legacy_cpu_only_keeps_default_memory():
    name, size = sizes.resolve(_row(mem_limit="", cpu_limit="2"))
    assert name == "custom"
    assert size == sizes.AppSize("1g", 2.0)


def test_invalid_legacy_cpu_raises_with_slug():
    with pytest.raises(ValueError, match="sales"):
        sizes.resolve(_row(cpu_limit="lots"))


def test_describe_words():
    assert sizes.describe(sizes.SIZES["small"]) == "1 GiB memory, 1 CPU"
    assert sizes.describe(sizes.SIZES["xsmall"]) == "512 MiB memory, 0.5 CPU"
    assert sizes.describe(sizes.SIZES["large"]) == "4 GiB memory, 4 CPUs"


def test_resources_payload():
    assert sizes.resources(sizes.SIZES["medium"]) == {"memory": "2g", "cpus": 2.0}


def test_catalogue_lists_every_class_in_order():
    cat = sizes.catalogue()
    assert [c["name"] for c in cat] == list(sizes.SIZES)
    assert cat[1] == {"name": "small", "memory": "1g", "cpus": 1.0, "label": "1 GiB memory, 1 CPU"}


@pytest.mark.parametrize("name", ["xsmall", "small", "medium", "large"])
def test_spec_uses_stored_class(name):
    spec = build_container_spec(_row(size=name), defaults=DEFAULTS, data_dir="/data")
    assert spec["mem_limit"] == sizes.SIZES[name].mem_limit
    assert spec["cpus"] == sizes.SIZES[name].cpus


def test_spec_unsized_is_todays_platform_default():
    spec = build_container_spec(_row(), defaults=DEFAULTS, data_dir="/data")
    assert (spec["mem_limit"], spec["cpus"]) == ("1g", 1.0)


def test_spec_legacy_limits_still_honoured():
    spec = build_container_spec(_row(mem_limit="3g", cpu_limit="1.5"), defaults=DEFAULTS, data_dir="/data")
    assert (spec["mem_limit"], spec["cpus"]) == ("3g", 1.5)


def test_spec_size_beats_legacy():
    spec = build_container_spec(_row(size="large", mem_limit="3g", cpu_limit="1.5"), defaults=DEFAULTS, data_dir="/data")
    assert (spec["mem_limit"], spec["cpus"]) == ("4g", 4.0)


def test_short_form():
    assert sizes.short("1g", 1.0) == "1g, 1 CPU"
    assert sizes.short("512m", 0.5) == "512m, 0.5 CPU"
    assert sizes.short("4g", 4.0) == "4g, 4 CPUs"
    assert sizes.short("3g", None) == "3g"


def test_label_for_a_class_and_for_custom_limits():
    assert sizes.label_for("medium", {"memory": "2g", "cpus": 2.0}) == "2 GiB memory, 2 CPUs"
    assert sizes.label_for("custom", {"memory": "3g", "cpus": 1.5}) == "3g memory, 1.5 CPUs"
    assert sizes.label_for("custom", {"memory": "3g", "cpus": None}) == "3g memory"
    assert sizes.label_for("custom", None) == ""


def test_unsized_app_takes_the_instance_default_memory_and_cpus():
    defaults = {**DEFAULTS, "default_mem_limit": "2g", "default_cpus": 2.0}
    spec = build_container_spec(_row(), defaults=defaults, data_dir="/data")
    assert (spec["mem_limit"], spec["cpus"]) == ("2g", 2.0)


def test_instance_default_matching_a_class_reports_its_name():
    defaults = {"default_mem_limit": "2g", "default_cpus": 2.0}
    assert sizes.resolve(_row(), defaults)[0] == "medium"


def test_instance_default_matching_no_class_is_custom():
    defaults = {"default_mem_limit": "3g", "default_cpus": 1.5}
    name, size = sizes.resolve(_row(), defaults)
    assert name == "custom"
    assert size == sizes.AppSize("3g", 1.5)


def test_stored_size_ignores_the_instance_default():
    defaults = {**DEFAULTS, "default_mem_limit": "3g", "default_cpus": 3.0}
    spec = build_container_spec(_row(size="xsmall"), defaults=defaults, data_dir="/data")
    assert (spec["mem_limit"], spec["cpus"]) == ("512m", 0.5)


def test_legacy_partial_limits_fill_from_the_instance_default():
    defaults = {"default_mem_limit": "2g", "default_cpus": 2.0}
    name, size = sizes.resolve(_row(cpu_limit="1.5"), defaults)
    assert (name, size) == ("custom", sizes.AppSize("2g", 1.5))


def test_invalid_instance_default_cpus_names_the_slug():
    with pytest.raises(ValueError, match="sales"):
        sizes.resolve(_row(), {"default_cpus": "lots"})
