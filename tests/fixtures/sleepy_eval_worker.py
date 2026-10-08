"""A stand-in for ``src/_schema_eval_worker.py`` that WAITS instead of computing.

Wall time passes and no CPU is used, which is what a starved child looks like from outside: slow,
but not busy. It runs the real worker's ``main()`` (the real caps, the real payload handling, the
real reply) with an ``evaluate`` that sleeps, so ``tests/test_schema_evaluation.py`` can tell a bound
on CPU time from a bound on the wall clock without needing a loaded machine.
"""

import time

from src import _schema_eval_worker as worker

#: Longer than the CPU bound the tests shrink to (1 s), shorter than anything else.
WAIT_S = 2.5


def _sleepy_evaluate(instance, schema):
    time.sleep(WAIT_S)
    return {"verdict": "ok", "message": ""}


if __name__ == "__main__":
    worker.evaluate = _sleepy_evaluate
    worker.main()
