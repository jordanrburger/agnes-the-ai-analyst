from __future__ import annotations

import pytest

from src.corporate_memory.agreement import Version, winner


def _version(statement: str, *people: str) -> Version:
    return Version(statement, [f"prop_{statement}"], set(people))


@pytest.mark.parametrize(
    ("stored", "versions", "expected"),
    [
        ({"petr"}, [_version("30 days", "jana")], None),
        ({"petr"}, [_version("30 days", "jana", "eva")], "30 days"),
        ({"petr", "ota"}, [_version("30 days", "jana", "eva")], None),
        ({"petr"}, [_version("30 days", "jana", "eva"), _version("90 days", "ota", "ivo")], None),
        ({"petr"}, [_version("30 days", "jana", "eva", "ivo"), _version("90 days", "ota", "max")], "30 days"),
        (set(), [_version("30 days", "jana")], None),
    ],
)
def test_the_version_more_people_said_wins_only_when_it_is_clear(stored, versions, expected):
    chosen = winner(stored, versions)
    assert (chosen.statement if chosen else None) == expected
