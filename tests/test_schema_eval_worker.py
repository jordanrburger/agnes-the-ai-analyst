"""`src/_schema_eval_worker.py`: the child that evaluates a caller-supplied JSON Schema.

It is run the way the API runs it (`python -m src._schema_eval_worker`, one JSON object in,
one out) and never imported and called in the test process: `_cap_memory` caps the address
space of whatever process calls it. Nothing here imports `app`, on purpose, so the file
also runs in a bare interpreter with only jsonschema and pytest installed.
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _fan_out(depth: int) -> dict:
    """`anyOf: [d(n-1), d(n-1)]` all the way down: 2**depth evaluations, no regex, and every
    failed branch's error kept alive as it goes."""
    defs: dict = {"d0": {"type": "integer"}}
    for i in range(1, depth):
        ref = {"$ref": f"#/$defs/d{i - 1}"}
        defs[f"d{i}"] = {"anyOf": [ref, ref]}
    return {"$defs": defs, "$ref": f"#/$defs/d{depth - 1}"}


def _run_module(payload: dict) -> dict:
    proc = subprocess.run(
        [sys.executable, "-m", "src._schema_eval_worker"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    return json.loads(proc.stdout)


@pytest.mark.parametrize(
    ("instance", "schema", "verdict"),
    [
        (1, {"type": "integer"}, "ok"),
        ("a", {"type": "integer"}, "mismatch"),
        (1, {"type": "not-a-type"}, "schema"),
        (1, {"$ref": "#/$defs/missing"}, "unevaluable"),
    ],
)
def test_the_worker_answers_each_case_with_its_verdict(instance, schema, verdict):
    assert _run_module({"instance": instance, "schema": schema})["verdict"] == verdict


def test_a_mismatch_carries_jsonschemas_own_words():
    reply = _run_module({"instance": "a", "schema": {"type": "integer"}})
    assert reply == {"verdict": "mismatch", "message": "'a' is not of type 'integer'"}


def test_capping_memory_is_best_effort_wherever_it_cannot_be_done():
    """macOS refuses to lower RLIMIT_AS and has no /proc, and the worker must still work
    there (developer machines); on Linux the cap is real and an ordinary evaluation fits."""
    snippet = (
        "from src import _schema_eval_worker as worker\n"
        "worker._cap_memory()\n"
        "print(worker.evaluate(1, {'type': 'integer'})['verdict'])\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", snippet],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    assert proc.stdout.strip() == "ok"


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_AS is only enforced on Linux")
def test_a_schema_that_outgrows_its_memory_allowance_is_a_verdict_not_a_crash():
    """Neither time bound — CPU or wall-clock — bounds memory: this schema keeps every failed
    branch's error alive and grew a child to hundreds of megabytes in a few seconds. With the cap
    the allocation that crosses it fails and the worker answers, in well under a second."""
    snippet = (
        "import json, sys\n"
        "from src import _schema_eval_worker as worker\n"
        "args = json.load(sys.stdin)\n"
        "worker._cap_memory(64 * 1024 * 1024)\n"
        "json.dump(worker.evaluate(args['instance'], args['schema']), sys.stdout)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", snippet],
        input=json.dumps({"instance": "not-an-integer", "schema": _fan_out(30)}),
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    assert json.loads(proc.stdout) == {
        "verdict": "unevaluable",
        "message": "it needed more memory than one evaluation may use",
    }


def test_a_child_left_running_by_a_dead_parent_stops_at_its_cpu_allowance():
    """The parent kills the child at its wall-clock bound, but a parent that was itself killed
    mid-evaluation leaves the child re-parented to init and running at full speed."""
    snippet = "from src import _schema_eval_worker as worker\nworker._cap_cpu(1)\nwhile True:\n    pass\n"
    proc = subprocess.run([sys.executable, "-c", snippet], capture_output=True, timeout=60, cwd=REPO_ROOT, check=False)
    assert proc.returncode in (-signal.SIGXCPU, -signal.SIGKILL)


def test_main_applies_the_caps_before_it_reads_the_payload():
    """The helpers are tested one by one above; this is the wiring. `evaluate` is swapped for a
    probe that reports the limits `main()` left in force, so a `main()` that forgot one is caught."""
    from src import _schema_eval_worker as worker

    snippet = (
        "import json, resource\n"
        "from src import _schema_eval_worker as worker\n"
        "\n"
        "def probe(instance, schema):\n"
        "    vmsize = None\n"
        "    try:\n"
        "        with open('/proc/self/status') as status:\n"
        "            vmsize = next(int(l.split()[1]) * 1024 for l in status if l.startswith('VmSize:'))\n"
        "    except OSError:\n"
        "        pass\n"
        "    limits = {\n"
        "        'cpu': resource.getrlimit(resource.RLIMIT_CPU)[0],\n"
        "        'as': resource.getrlimit(resource.RLIMIT_AS)[0],\n"
        "        'vmsize': vmsize,\n"
        "    }\n"
        "    return {'verdict': 'ok', 'message': json.dumps(limits)}\n"
        "\n"
        "worker.evaluate = probe\n"
        "worker.main()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", snippet],
        input=json.dumps({"instance": 1, "schema": {}}),
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO_ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    limits = json.loads(json.loads(proc.stdout)["message"])

    assert limits["cpu"] == worker._CPU_LIMIT_SECONDS
    if sys.platform == "linux":
        mib = 1024 * 1024
        # Headroom ABOVE what the interpreter already uses, never an absolute 512 MiB.
        assert limits["as"] > 512 * mib
        assert limits["as"] <= limits["vmsize"] + 512 * mib
