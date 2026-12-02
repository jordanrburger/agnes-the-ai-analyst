from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.frozen_counts_only_drop import main

BEFORE = {"subprocess_call": {"tests/test_a.py": 3, "tests/test_b.py": 1}, "own_create_app": {}}


@pytest.mark.parametrize(
    ("after", "accepted"),
    [
        ({"subprocess_call": {"tests/test_a.py": 2}, "own_create_app": {}}, True),
        ({"subprocess_call": {"tests/test_a.py": 4, "tests/test_b.py": 1}, "own_create_app": {}}, False),
        (
            {"subprocess_call": {"tests/test_a.py": 3, "tests/test_b.py": 1}, "own_create_app": {"tests/test_c.py": 1}},
            False,
        ),
        ({"subprocess_call": {"tests/test_a.py": 3}, "own_create_app": {}, "fixed_sleep": {}}, False),
        ({"subprocess_call": {"tests/test_a.py": "2"}, "own_create_app": {}}, False),
    ],
)
def test_a_frozen_count_change_is_accepted_only_when_nothing_rises(
    tmp_path: Path, after: dict[str, dict[str, object]], accepted: bool
) -> None:
    before_path = tmp_path / "before.json"
    after_path = tmp_path / "after.json"
    before_path.write_text(json.dumps(BEFORE))
    after_path.write_text(json.dumps(after))

    assert (main(["--before", str(before_path), "--after", str(after_path)]) == 0) is accepted
