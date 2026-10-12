from __future__ import annotations

import re
from pathlib import Path

import yaml

FEATURES_FILE = Path(__file__).resolve().parent.parent / ".github" / "backlog" / "features.yml"
ALLOWED_AREAS = {
    "data",
    "agents",
    "skills",
    "memory",
    "data-apps",
    "artifacts",
    "surfaces",
    "auth",
    "infra",
    "observability",
}
ALLOWED_STATUSES = {"proposed", "active", "shipped", "archived"}
REQUIRED_KEYS = {"slug", "title", "area", "epic", "owner", "status", "goal"}
SLUG_PATTERN = re.compile(r"^[a-z0-9-]+$")


def _features() -> list[dict]:
    data = yaml.safe_load(FEATURES_FILE.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and isinstance(data.get("features"), list), (
        f"{FEATURES_FILE.name} must hold a top-level `features:` list"
    )
    return data["features"]


def test_every_feature_is_well_formed() -> None:
    features = _features()
    assert features, f"{FEATURES_FILE.name} lists no features"
    for feature in features:
        assert isinstance(feature, dict) and set(feature) == REQUIRED_KEYS, (
            f"feature {feature!r} must have exactly the keys {sorted(REQUIRED_KEYS)}"
        )
        slug = feature["slug"]
        assert isinstance(slug, str) and SLUG_PATTERN.match(slug), (
            f"slug {slug!r} must match {SLUG_PATTERN.pattern}; it becomes the `feature:<slug>` label"
        )
        assert feature["area"] in ALLOWED_AREAS, f"{slug}: area {feature['area']!r} not in {sorted(ALLOWED_AREAS)}"
        assert feature["status"] in ALLOWED_STATUSES, (
            f"{slug}: status {feature['status']!r} not in {sorted(ALLOWED_STATUSES)}"
        )
        epic = feature["epic"]
        assert epic is None or (type(epic) is int and epic > 0), f"{slug}: epic must be an issue number or null"
        owner = feature["owner"]
        assert owner is None or (isinstance(owner, str) and owner.strip()), f"{slug}: owner must be a login or null"
        for key in ("title", "goal"):
            assert isinstance(feature[key], str) and feature[key].strip(), f"{slug}: {key} must be non-empty text"


def test_slugs_are_unique() -> None:
    slugs = [feature["slug"] for feature in _features()]
    duplicates = sorted({slug for slug in slugs if slugs.count(slug) > 1})
    assert not duplicates, f"duplicate feature slugs: {duplicates}"
