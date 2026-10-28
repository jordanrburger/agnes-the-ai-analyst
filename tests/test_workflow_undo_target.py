from __future__ import annotations

import pytest

from src.workflows.service import undo_target_in


@pytest.mark.parametrize(
    ("lineage", "expected"),
    [
        ({}, None),
        ({1: None}, None),
        ({1: None, 2: None, 3: None, 4: 2}, 1),
        ({1: None, 2: None, 3: None}, 2),
        ({1: None, 2: None, 3: None, 4: 2, 5: 4}, 1),
        ({1: None, 3: None}, 1),
        ({1: None, 2: None, 4: None}, 2),
        ({1: None, 3: None, 4: 2}, 1),
        ({1: None, 2: None, 3: None, 4: 1}, None),
        ({1: None, 2: None, 3: None, 4: 4}, 3),
        ({1: None, 2: 3, 3: 2}, 1),
        ({1: None, 2: None, 3: None, 4: None, 5: 4}, 3),
        ({1: None, **{n: n - 1 for n in range(2, 2001)}}, None),
    ],
)
def test_undo_target_walks_the_lineage_over_gaps(lineage, expected):
    assert undo_target_in(lineage) == expected
