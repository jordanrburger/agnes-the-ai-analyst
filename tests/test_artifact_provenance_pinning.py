import pytest

from src.artifacts.provenance import PROVENANCE_UNKNOWN, pinned_through_run


def _entry(as_of="2026-10-20T10:00:00+00:00", version="v1", files="d1"):
    return {"table_id": "t", "version": version, "as_of": as_of, "files": files}


def test_restamp_with_same_data_keeps_earlier_as_of():
    first = _entry()
    second = _entry(as_of="2026-10-20T10:05:00+00:00")
    assert pinned_through_run({"t": first}, {"t": second}) == [first]


@pytest.mark.parametrize("changed", [{"files": "d2"}, {"version": "v2"}])
def test_changed_data_is_never_verified(changed):
    second = _entry(as_of="2026-10-20T10:05:00+00:00", **changed)
    assert pinned_through_run({"t": _entry()}, {"t": second}) == [{"table_id": "t", "unverified": PROVENANCE_UNKNOWN}]
