import pytest

from connectors.sharepoint import fork_guard

GUARD_MESSAGE = "os.fork is unsafe while filelock is changing descriptor ownership"


class _Proc:
    def __init__(self, failures, error):
        self.failures = failures
        self.error = error
        self.starts = 0

    def start(self):
        self.starts += 1
        if self.starts <= self.failures:
            raise self.error


@pytest.mark.parametrize(
    ("failures", "message", "starts", "raises"),
    [
        (0, GUARD_MESSAGE, 1, False),
        (3, GUARD_MESSAGE, 4, False),
        (fork_guard.FORK_GUARD_ATTEMPTS, GUARD_MESSAGE, fork_guard.FORK_GUARD_ATTEMPTS, True),
        (1, "cannot allocate memory", 1, True),
    ],
)
def test_the_convert_pool_waits_out_the_filelock_fork_guard_and_only_that(
    monkeypatch, failures, message, starts, raises
):
    monkeypatch.setattr(fork_guard.time, "sleep", lambda _seconds: None)
    proc = _Proc(failures, RuntimeError(message))
    if raises:
        with pytest.raises(RuntimeError):
            fork_guard.start_process(proc)
    else:
        fork_guard.start_process(proc)
    assert proc.starts == starts
