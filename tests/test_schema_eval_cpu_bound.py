"""`src/_schema_eval_worker.py`: the bound that decides is CPU time, and the parent chooses how much.

A wall-clock bound moves with the host's load: with every CPU busy, a child that needs 3 s of
CPU takes 15 s, and is refused for it (measured on Linux, 2 CPUs: 2.6 MB of JSON took 0.7 s idle
and 4.1 s beside one busy process per CPU). What a hostile schema burns is CPU, and so is what a
legitimate value needs, and neither changes when the host is busy. So the parent asks for CPU
seconds in the payload (`cpu_seconds`) and the worker holds itself to them with RLIMIT_CPU: the
KERNEL stops it, which a `re` match holding the GIL cannot get in the way of. The wall clock stays
as the parent's backstop for a child that is starved rather than busy.

Like `tests/test_schema_eval_worker.py` these run the worker the way the API runs it, in a child
process, and import nothing from `app`: they also run in a bare interpreter with only jsonschema
and pytest installed.
"""

from __future__ import annotations

import json
import resource
import signal
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _limits_left_by_main(payload: dict, *, raise_core: bool = False) -> dict:
    """Run `main()` with `evaluate` swapped for a probe that reports the limits in force when the
    evaluation would start. `raise_core` gives the process a core-dump allowance first, so a `main()`
    that leaves it alone is caught even where the default is already zero."""
    snippet = (
        "import json, resource\n"
        "from src import _schema_eval_worker as worker\n"
        f"if {raise_core!r}:\n"
        "    soft, hard = resource.getrlimit(resource.RLIMIT_CORE)\n"
        "    if hard == resource.RLIM_INFINITY or hard >= 1 << 20:\n"
        "        resource.setrlimit(resource.RLIMIT_CORE, (1 << 20, hard))\n"
        "\n"
        "def probe(instance, schema):\n"
        "    limits = {\n"
        "        'cpu': resource.getrlimit(resource.RLIMIT_CPU),\n"
        "        'core': resource.getrlimit(resource.RLIMIT_CORE),\n"
        "    }\n"
        "    return {'verdict': 'ok', 'message': json.dumps(limits)}\n"
        "\n"
        "worker.evaluate = probe\n"
        "worker.main()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", snippet],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    return json.loads(json.loads(proc.stdout)["message"])


def test_main_holds_the_child_to_the_cpu_seconds_the_payload_asks_for():
    limits = _limits_left_by_main({"instance": 1, "schema": {}, "cpu_seconds": 3})
    assert limits["cpu"] == [3, 5], "the soft limit that stops it, and the hard one two seconds behind"


def test_main_rounds_a_fractional_ask_up_because_the_kernel_counts_whole_seconds():
    assert _limits_left_by_main({"instance": 1, "schema": {}, "cpu_seconds": 2.5})["cpu"][0] == 3
    assert _limits_left_by_main({"instance": 1, "schema": {}, "cpu_seconds": 0.2})["cpu"][0] == 1


@pytest.mark.parametrize(
    "asked",
    ["absent", 0, -4, "5", True, None, float("nan"), float("inf"), 10**9],
    ids=["absent", "zero", "negative", "a string", "a boolean", "null", "nan", "infinity", "more than the ceiling"],
)
def test_main_answers_a_nonsense_or_excessive_ask_with_the_ceiling(asked):
    """The ceiling is what an orphaned child is held to, and it is what a payload that says nothing
    sensible gets: never no limit, and never more than the ceiling."""
    from src import _schema_eval_worker as worker

    payload: dict = {"instance": 1, "schema": {}}
    if asked != "absent":
        payload["cpu_seconds"] = asked
    assert _limits_left_by_main(payload)["cpu"][0] == worker._CPU_LIMIT_SECONDS


def test_main_leaves_no_core_dump_behind_the_signal_that_now_ends_a_runaway():
    """SIGXCPU's default action is to dump core, and a runaway child can hold hundreds of megabytes."""
    assert _limits_left_by_main({"instance": 1, "schema": {}}, raise_core=True)["core"] == [0, 0]


def test_a_child_held_to_its_cpu_seconds_is_stopped_by_the_kernel_and_the_parent_can_tell():
    """`^(a+)+$` against a near-match burns CPU for hours inside one `re` call. It is stopped by
    SIGXCPU (the soft limit), not by the hard limit's SIGKILL, which a parent could not tell from an
    out-of-memory kill.

    What is bounded is CPU time, not wall time, so this asserts on the CHILD's own CPU usage (the
    `RUSAGE_CHILDREN` delta this one subprocess accounts for) rather than on how long it took to get
    scheduled: a busy host can take many wall seconds to hand a 1-CPU-second child its second, and a
    wall-clock assertion here would be exactly the load-dependent flakiness this bound removes from
    the evaluator itself (measured: a loaded run of this same case took over 11 s of wall time at 3x
    CPU oversubscription, next to ~1 s idle). `subprocess.run`'s own `timeout=30` is still the backstop
    against a child that never terminates at all."""
    payload = {
        "instance": "a" * 32 + "!",
        "schema": {"type": "string", "pattern": "^(a+)+$"},
        "cpu_seconds": 1,
    }
    cpu_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    proc = subprocess.run(
        [sys.executable, "-m", "src._schema_eval_worker"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        cwd=REPO_ROOT,
        check=False,
    )
    cpu_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    assert proc.returncode == -signal.SIGXCPU
    cpu_used = (cpu_after.ru_utime - cpu_before.ru_utime) + (cpu_after.ru_stime - cpu_before.ru_stime)
    # 1 requested, held to at most the hard limit two seconds behind (`_cap_cpu`): never the unrelated
    # 15 s ceiling a reverted fix would burn through, whatever the host's load.
    assert cpu_used < 3, f"held to 1 CPU second plus the hard limit's 2-second grace, used {cpu_used:.2f}"
