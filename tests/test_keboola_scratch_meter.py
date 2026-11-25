from __future__ import annotations

from connectors.keboola.scratch_meter import measure_scratch, sample_scratch, watch_scratch

MIB = 2**20


def _fill(path, mib):
    path.write_bytes(b"\0" * (mib * MIB))


def test_peak_is_the_largest_sample_over_growing_and_shrinking_scratch(tmp_path):
    export = tmp_path / "kbc-export-orders"
    slices = tmp_path / "kbc-slice-orders"
    export.mkdir()
    slices.mkdir()
    with measure_scratch() as meter:
        assert meter.peak is None
        watch_scratch(export)
        watch_scratch(slices)
        _fill(slices / "slice-0", 4)
        sample_scratch()
        small = meter.peak
        _fill(export / "orders.csv", 8)
        sample_scratch()
        big = meter.peak
        (slices / "slice-0").unlink()
        sample_scratch()
    assert 4 * MIB <= small < big
    assert 12 * MIB <= big < 13 * MIB
    assert meter.peak == big


def test_sampling_outside_a_measurement_does_nothing(tmp_path):
    watch_scratch(tmp_path)
    sample_scratch()
    with measure_scratch() as meter:
        pass
    assert meter.peak is None
