# Company-brain evaluator: running a change check

This runbook is for the person who runs the evaluator's change check: one change to the company brain, scored on the
synthetic Example Outfitters cases, baseline arm against candidate arm, on the local bench stack. The design is
[`docs/superpowers/specs/2026-10-14-company-brain-evaluator-design.md`](../superpowers/specs/2026-10-14-company-brain-evaluator-design.md).

Every command runs from a checkout of this repository with its virtualenv active.

## Ground rules

- **Synthetic only.** Every document, fact, case and user is invented and committed under
  `tests/fixtures/eval/outfitters/`. No customer data, prompt, rubric or workbook is used, referenced or loaded.
- **No secret goes into a file.** A key lives in the shell as an environment variable, and commands name only the
  variable (`--api-key-env`).
- **No paid run starts without spend approval.** A run prints its estimate and answer count before its first call and
  stops at `--max-usd`. Paid runs go to Jordan through the brain coordinator first. `--provider scripted` makes no
  model call and needs no approval.

## The fixture

`tests/fixtures/eval/outfitters/` holds the documents, `facts.jsonl`, the training/held-out split, the held-out case
sets (`heldout/regression.yaml`, `heldout/graph.yaml`) and `protocol.lock`, which pins all of them by sha256. The
generator rebuilds it byte for byte from the committed seed:

```bash
.venv/bin/python -m scripts.eval.cases_gen --out tests/fixtures/eval/outfitters
```

Changing anything the lock pins is a new lock version, committed in the same PR. `run_eval check` refuses to start on a
mismatch and names the file that differs. `tests/fixtures/eval/outfitters/mini/` is a small fixture with its own lock
for tests and model-free runs.

## The stack

`run_eval check` does not start the stack. Bring the bench stack up with `scripts/bench_memory/stack.sh up` (it needs an
Anthropic key) and provision the company's users; the check refuses with a pointer when no stack is running or an asker
is missing.

## Running a check

A model-free run, for checking the plumbing end to end:

```bash
.venv/bin/python -m scripts.eval.run_eval check --tier proposal --kind prompt --candidate prompt.md \
  --targets tests/fixtures/eval/outfitters/mini/targets.yaml \
  --lock tests/fixtures/eval/outfitters/mini/protocol.lock --provider scripted --max-usd 0 --out <dir>
```

A paid run names its judge credential and a cap:

```bash
.venv/bin/python -m scripts.eval.run_eval check --tier proposal --kind prompt --candidate prompt.md \
  --targets <target cases>.yaml --lock tests/fixtures/eval/outfitters/protocol.lock \
  --provider anthropic --api-key-env ANTHROPIC_API_KEY --max-usd 2 --out <dir>
```

- `--tier proposal` is the everyday check: at most 3 targets, the nearest regression cases and a leak probe, and a
  cached baseline. `--tier comparison` runs the whole regression set with a second judge; it is for Tests A and B and
  runs only on approval.
- `--kind` names the change; `run_eval check --help` lists the kinds.
- The run writes `result.json`, `summary.md` and `answers.jsonl` to `--out`, and exits 0 only on `verified`.
- A run stopped by its cap prints the command that resumes it.
