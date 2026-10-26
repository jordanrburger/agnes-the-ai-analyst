import pytest

from scripts.ci import mq_triage
from scripts.ci.ejection_retest import files_to_retest, unfinished_files

UNIVERSE = {"tests/test_a.py", "tests/test_b.py", "tests/test_c.py", "tests/test_d.py"}
COLLECTED = ["tests/test_a.py::test_1", "tests/test_a.py::test_2", "tests/test_b.py::test_1", "tests/test_c.py::test_1"]


@pytest.mark.parametrize(
    ("done", "unfinished"),
    [
        pytest.param(COLLECTED, {"tests/test_d.py"}, id="only-a-file-no-shard-collected"),
        pytest.param(
            ["tests/test_a.py::test_1", "tests/test_b.py::test_1"],
            {"tests/test_a.py", "tests/test_c.py", "tests/test_d.py"},
            id="a-file-stopped-halfway-and-one-never-reached",
        ),
        pytest.param([], UNIVERSE, id="nothing-finished"),
    ],
)
def test_a_file_counts_as_finished_only_when_every_collected_test_in_it_finished(done, unfinished):
    assert unfinished_files(UNIVERSE, COLLECTED, done) == unfinished


@pytest.mark.parametrize(
    ("verdict", "unfinished", "files"),
    [
        pytest.param(mq_triage.CAUSED_BY_AHEAD, {"tests/test_c.py"}, [], id="caused-by-ahead-reruns-nothing"),
        pytest.param(mq_triage.QUEUE_CONFLICT, {"tests/test_c.py"}, [], id="conflict-reruns-nothing"),
        pytest.param(mq_triage.INFRA_CRASH, {"tests/test_c.py"}, ["tests/test_a.py"], id="crash-reruns-failed"),
        pytest.param(mq_triage.FLAKY_SINGLE, {"tests/test_c.py"}, ["tests/test_a.py"], id="flaky-reruns-failed"),
        pytest.param(
            mq_triage.OWN_DEFECT,
            {"tests/test_c.py"},
            ["tests/test_a.py", "tests/test_c.py"],
            id="own-defect-reruns-failed-and-unfinished",
        ),
        pytest.param(mq_triage.UNKNOWN, None, None, id="no-queue-record-means-full-suite"),
    ],
)
def test_the_verdict_decides_what_the_pr_reruns(verdict, unfinished, files):
    assert files_to_retest(verdict, ["tests/test_a.py"], unfinished) == files
