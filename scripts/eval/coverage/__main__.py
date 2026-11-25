from __future__ import annotations

import argparse
import json
import shlex
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from scripts.eval.company_build import (
    BuildRefused,
    Fixture,
    SavedBuild,
    document_work,
    load_fixture,
    pinned_build,
    table_part_limits,
)
from scripts.eval.coverage.design import (
    DEFAULT_TAKE_ALL_ROWS,
    TAKE_ALL,
    Design,
    DesignError,
    TakeAllRule,
    build_frame,
    make_design,
    proportional,
    read_design,
    without_documents,
    write_design,
)
from scripts.eval.coverage.estimators import false_merge_bound, two_phase
from scripts.eval.coverage.label import (
    DEFAULT_EFFORT,
    DEFAULT_THINKING_TOKENS,
    EFFORTS,
    LABEL_PART_ROWS,
    LabelDoc,
    LabelRefused,
    build_requests,
    label_parts,
    collect_batch,
    label_cost,
    read_labels,
    score_labeller,
    unusable_documents,
    submit_batch,
    write_requests,
)
from scripts.eval.coverage.production import gaps_in_truth_scope, in_truth_scope, label_facts, phase_two_doc
from scripts.eval.coverage.readers import ADMIN, http_search, live_existence, pick_readers
from scripts.eval.coverage.report import validation_markdown
from scripts.eval.coverage.units import (
    COVERAGE_METRIC,
    LABEL_METRICS,
    build_units,
    entity_forms,
    graph_mentions,
    mention_shares,
    type_aliases,
)
from scripts.eval.coverage.validate import (
    Arrays,
    estimate_sample,
    repeated_draws,
    simulate_false_merges,
    simulate_two_phase,
)
from scripts.eval.extraction_sample import document_kind
from scripts.eval.checks import CheckRefused
from scripts.eval.credentials import CredentialMissing
from scripts.eval.lock import Lock, LockMismatch, load_lock, verify_lock

DEFAULT_LOCK = Path("tests/fixtures/eval/outfitters_wide/protocol.stage1r.lock")
TWO_PHASE_SCENARIOS = ((0.03, 0.03, 0.05), (0.03, 0.15, 0.05), (0.03, 0.30, 0.05))
MERGE_SCENARIOS = (0, 10, 40, 160)


def _load(path: Path) -> tuple[Lock, Fixture]:
    lock = load_lock(path)
    verify_lock(lock)
    return lock, load_fixture(lock)


def _frame(lock: Lock, fixture: Fixture, rule: TakeAllRule) -> dict[str, list[str]]:
    limits = table_part_limits(lock)
    rows = ((d.id, d.text, len(document_work(d, limits).parts or ())) for d in fixture.documents)
    return build_frame(rows, document_kind, rule)


def _rule(args: argparse.Namespace) -> TakeAllRule:
    if args.no_take_all:
        return TakeAllRule(min_table_rows=0, table_parts=False)
    return TakeAllRule(min_table_rows=args.take_all_rows, table_parts=True)


def _audience_of(fixture: Fixture) -> dict[str, str]:
    return {d.id: d.audience for d in fixture.documents}


def _print(body: Any) -> None:
    print(json.dumps(body, indent=2, sort_keys=True))


def cmd_design(args: argparse.Namespace) -> int:
    lock, fixture = _load(args.lock)
    rule = _rule(args)
    frame = _frame(lock, fixture, rule)
    design = make_design(frame, proportional(frame, args.total), args.seed, rule)
    write_design(design, args.out, lock_sha256=lock.sha256, total=args.total)
    rows = {s: f"{len(design.sample.get(s, ()))} of {len(docs)}" for s, docs in design.frame.items()}
    print(f"design: {len(design.documents())} documents, seed {args.seed}, take-all {rule.as_dict()} -> {args.out}")
    _print(rows)
    return 0


def _design(args: argparse.Namespace, lock: Lock) -> Design:
    design, identity = read_design(args.design)
    if identity.get("lock_sha256") not in (None, lock.sha256):
        raise DesignError(f"{args.design} was drawn for another lock; draw a new design")
    return design


def _reported_name(metric: str, labelled: bool) -> str:
    if metric == "fact":
        return "fact_within_ontology" if labelled else COVERAGE_METRIC
    if metric == "entity":
        return "entity_recall"
    return metric


def _estimates(
    units_by_reader: Mapping[str, Any],
    design: Design,
    truth_by_reader: Mapping[str, Any] | None,
    labelled: bool,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for reader, units in units_by_reader.items():
        arrays = Arrays.of(units, design.frame)
        truth = Arrays.of(truth_by_reader[reader], design.frame) if truth_by_reader else None
        row: dict[str, Any] = {}
        for metric in LABEL_METRICS:
            estimate = estimate_sample(arrays, design.sample, design.population(), metric)
            if estimate is None:
                continue
            name = _reported_name(metric, labelled)
            row[name] = estimate.as_dict()
            against = "fact" if metric == COVERAGE_METRIC else metric
            if truth is not None and not (labelled and metric == "fact"):
                value = truth.truth(against)
                if value is not None:
                    row[name]["truth"] = round(1 - value if metric == "split" else value, 5)
        out[reader] = row
    return out


def cmd_estimate(args: argparse.Namespace) -> int:
    lock, fixture = _load(args.lock)
    build = pinned_build(lock)
    design = _design(args, lock)
    audience_of = _audience_of(fixture)
    readers = pick_readers(args.readers)
    docs = [d.id for d in fixture.documents]
    truth = {r.name: build_units(fixture.facts, build.extracted, docs, r.readable(audience_of)) for r in readers}
    if args.labels:
        labels = read_labels(args.labels)
        missing = sorted(set(design.documents()) - set(labels))
        if missing and args.drop_unlabelled:
            design = without_documents(design, missing)
            print(
                f"estimate: left {len(missing)} unlabelled documents out of the population: {missing}", file=sys.stderr
            )
        elif missing:
            raise LabelRefused(
                f"{len(missing)} sampled documents have no usable labels, e.g. {missing[:3]}; "
                "an unlabelled document would count as stating nothing"
            )
        stated = label_facts(labels, build.extracted)
        if args.truth_scope:
            stated = in_truth_scope(stated, labels, fixture.facts)
        gaps = (
            gaps_in_truth_scope(labels, fixture.facts)
            if args.truth_scope
            else {doc: len(body.get("unrepresentable") or []) for doc, body in labels.items()}
        )
        units = {
            r.name: build_units(stated, build.extracted, docs, r.readable(audience_of), unrepresentable=gaps)
            for r in readers
        }
        body: dict[str, Any] = {
            "source": [str(p) for p in args.labels],
            "left_out": missing,
            "estimates": _estimates(units, design, truth, labelled=True),
        }
        if args.second_labels:
            body["two_phase"] = _two_phase(design, labels, read_labels(args.second_labels), build, args.seed)
    else:
        body = {"source": "truth", "estimates": _estimates(truth, design, truth, labelled=False)}
    _print(body)
    return 0


def _two_phase(
    design: Design,
    first: Mapping[str, Mapping[str, Any]],
    second: Mapping[str, Mapping[str, Any]],
    build: SavedBuild,
    seed: int,
) -> dict[str, Any] | None:
    rows: dict[str, list[Mapping[str, Any]]] = {}
    for row in build.extracted:
        rows.setdefault(str(row["doc_id"]), []).append(row)
    stratum_of = design.stratum_of()
    docs = [
        phase_two_doc(stratum_of[doc], doc, first[doc], second.get(doc), rows.get(doc, []))
        for doc in design.documents()
        if doc in first
    ]
    result = two_phase(docs, design.population(), np.random.default_rng(seed))
    return result.as_dict() if result else None


def _label_docs(fixture: Fixture, design: Design) -> list[LabelDoc]:
    documents = {d.id: d for d in fixture.documents}
    facts: dict[str, int] = {}
    entities: dict[str, set[str]] = {}
    for fact in fixture.facts:
        for doc in fact.get("docs") or [fact["doc"]]:
            facts[str(doc)] = facts.get(str(doc), 0) + 1
            entities.setdefault(str(doc), set()).update(
                str(fact[side]) for side in ("subject", "object") if not str(fact[side]).startswith("value:")
            )
    return [
        LabelDoc(doc, documents[doc].name, documents[doc].text, facts.get(doc, 0), len(entities.get(doc, ())))
        for doc in design.documents()
    ]


def cmd_label(args: argparse.Namespace) -> int:
    lock, fixture = _load(args.lock)
    build = pinned_build(lock)
    design = _design(args, lock)
    if args.model == build.manifest.get("extraction_model"):
        raise LabelRefused(f"the labeller must differ from the extractor; the build was extracted by {args.model}")
    wanted = _label_docs(fixture, design)
    if args.documents:
        chosen = {line.strip() for line in args.documents.read_text(encoding="utf-8").splitlines() if line.strip()}
        unknown = sorted(chosen - {doc.doc_id for doc in wanted})
        if unknown:
            raise LabelRefused(f"{args.documents} names documents outside the design: {unknown[:3]}")
        wanted = [doc for doc in wanted if doc.doc_id in chosen]
    if args.retry_unusable:
        retry = set(unusable_documents(args.retry_unusable))
        if not retry:
            raise LabelRefused(f"{args.retry_unusable} has no unusable document to retry")
        wanted = [replace(doc, min_max_tokens=args.min_max_tokens) for doc in wanted if doc.doc_id in retry]
    docs = [part for doc in wanted for part in label_parts(doc, args.part_rows)]
    effort = None if args.effort == "none" else args.effort
    requests = build_requests(docs, build.ontology_text, args.model, args.thinking_tokens, effort)
    cost = label_cost(docs, build.ontology_text, args.model, args.thinking_tokens, batch=args.batch)
    plan = {
        "command": args.command_line,
        "lock_sha256": lock.sha256,
        "design": str(args.design),
        "model": args.model,
        "batch": args.batch,
        "thinking_tokens": args.thinking_tokens,
        "effort": args.effort,
        "cost": cost.as_dict(),
    }
    write_requests(args.out, requests, plan)
    print(
        f"label: {cost.documents} documents in {cost.requests} requests, model {args.model}, {'batch' if args.batch else 'standard'} pricing; "
        f"input {cost.input_tokens:,} tokens, expected output {cost.expected_output_tokens:,}; "
        f"expected ${cost.expected_usd:.2f}, worst case ${cost.worst_usd:.2f}; requests in {args.out}"
    )
    if not args.submit:
        print("label: no request sent; pass --submit with --batch, --max-usd and --api-key-env to send them")
        return 0
    if not args.batch:
        raise LabelRefused("--submit sends a Message Batch only; pass --batch")
    if args.max_usd is None:
        raise LabelRefused("--submit needs --max-usd")
    from scripts.eval.credentials import anthropic_provider

    client, _ = anthropic_provider(args.api_key_env).client(args.model)
    batch_id = submit_batch(client, args.out, cost, args.max_usd)
    print(f"label: submitted batch {batch_id}; collect it with `label-collect --out {args.out}`")
    return 0


def cmd_label_collect(args: argparse.Namespace) -> int:
    from scripts.eval.credentials import anthropic_provider

    plan = json.loads((args.out / "label_plan.json").read_text(encoding="utf-8"))
    client, _ = anthropic_provider(args.api_key_env).client(plan["model"])
    _print(collect_batch(client, args.out, plan["model"]))
    return 0


def cmd_label_score(args: argparse.Namespace) -> int:
    lock, fixture = _load(args.lock)
    build = pinned_build(lock)
    labels = read_labels(args.labels)
    _print(score_labeller(fixture.facts, labels, build.extracted, document_kind))
    return 0


def _mentions(fixture: Fixture, build: SavedBuild) -> list[tuple[str, str, str]]:
    shares = mention_shares(graph_mentions(build.extracted, entity_forms(fixture.facts)))
    return [(doc, gid, entity) for doc, gid, entity, _ in shares]


def cmd_merge_checks(args: argparse.Namespace) -> int:
    lock, fixture = _load(args.lock)
    build = pinned_build(lock)
    rng = np.random.default_rng(args.seed)
    frame = sorted(
        (str(row["doc_id"]), gid) for row in build.extracted for gid in {str(n["id"]) for n in row.get("nodes") or []}
    )
    quotes = {
        (str(row["doc_id"]), str(node["id"])): [str(e.get("quote") or "") for e in node.get("evidence") or []]
        for row in build.extracted
        for node in row.get("nodes") or []
    }
    from scripts.eval.coverage.estimators import draw_pair_checks

    pairs = draw_pair_checks(frame, rng, args.checks)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        for position, (first, second) in enumerate(pairs):
            row = {
                "check": position,
                "node": first[1],
                "first": {"doc_id": first[0], "quotes": quotes.get(first, [])},
                "second": {"doc_id": second[0], "quotes": quotes.get(second, [])},
                "same_entity": None,
            }
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"merge-checks: {len(pairs)} pair checks from {len(frame)} graph mentions -> {args.out}")
    print("merge-checks: set same_entity to true or false on every row, then run merge-bound")
    return 0


def cmd_merge_bound(args: argparse.Namespace) -> int:
    rows = [json.loads(line) for line in args.verdicts.read_text(encoding="utf-8").splitlines() if line.strip()]
    open_rows = [row["check"] for row in rows if row.get("same_entity") is None]
    if open_rows:
        raise LabelRefused(f"{len(open_rows)} pair checks have no verdict, e.g. {open_rows[:5]}")
    different = sum(1 for row in rows if row["same_entity"] is False)
    _print(false_merge_bound(different, len(rows), args.alpha).as_dict())
    return 0


def cmd_readers_live(args: argparse.Namespace) -> int:
    from scripts.eval.checks import connect

    lock, fixture = _load(args.lock)
    build = pinned_build(lock)
    design = _design(args, lock)
    driver, tokens = connect(args.base_url, args.instance_dir)
    search = http_search(args.base_url, tokens, driver.admin.token)
    audience_of = _audience_of(fixture)
    sampled = set(design.documents())
    forms = entity_forms(fixture.facts)
    graph_type = {truth_type: kind for kind, truth_type in type_aliases(build.extracted, forms).items()}
    names: dict[str, list[str]] = {}
    for fact in fixture.facts:
        for side in ("subject", "object"):
            entity = str(fact[side])
            if not entity.startswith("value:"):
                held = names.setdefault(entity, [])
                for name in [fact[f"{side}_name"], *(fact.get(f"{side}_aliases") or [])]:
                    if name and str(name) not in held:
                        held.append(str(name))
    out: dict[str, dict[str, Any]] = {}
    for reader in pick_readers(args.readers):
        if reader.name != ADMIN and reader.name not in tokens:
            out[reader.name] = {"error": "no token for this user on the stack"}
            continue
        readable = reader.readable(audience_of)
        wanted = sorted(
            {
                str(fact[side])
                for fact in fixture.facts
                for side in ("subject", "object")
                if not str(fact[side]).startswith("value:")
                and any(d in sampled and readable(d) for d in fact.get("docs") or [fact["doc"]])
            }
        )
        offline = {e for (doc, _), ents in graph_mentions(build.extracted, forms, readable).items() for e in ents}
        live = live_existence(((e, names[e], forms[e]) for e in wanted), search, reader.name, graph_type)
        expected = {e: e in offline for e in wanted}
        out[reader.name] = {
            "reader": reader.label(),
            "entities": len(wanted),
            "offline_found": sum(expected.values()),
            "live_found": sum(live.values()),
            "only_offline": sorted(e for e in wanted if expected[e] and not live[e])[:20],
            "only_live": sorted(e for e in wanted if live[e] and not expected[e])[:20],
        }
    _print(out)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    started = time.monotonic()
    lock, fixture = _load(args.lock)
    build = pinned_build(lock)
    rng = np.random.default_rng(args.seed)
    audience_of = _audience_of(fixture)
    docs = [d.id for d in fixture.documents]
    rule = TakeAllRule(min_table_rows=args.take_all_rows, table_parts=True)
    with_take_all = _frame(lock, fixture, rule)
    without = _frame(lock, fixture, TakeAllRule(min_table_rows=0, table_parts=False))
    by_kind_census = dict(without)
    by_kind_census[TAKE_ALL] = by_kind_census.pop("price-list")
    designs: list[tuple[str, Mapping[str, Sequence[str]], Mapping[str, int]]] = []
    for total in args.totals:
        designs.append((f"proportional {total}, no take-all", without, proportional(without, total)))
        designs.append((f"proportional {total} + take-all rule", with_take_all, proportional(with_take_all, total)))
    designs.append(("proportional 400 + every price list (card 1)", by_kind_census, proportional(by_kind_census, 400)))
    readers = pick_readers(args.readers)
    units = {r.name: build_units(fixture.facts, build.extracted, docs, r.readable(audience_of)) for r in readers}
    sampling: list[dict[str, Any]] = []
    for name, frame, allocation in designs:
        for reader in readers:
            arrays = Arrays.of(units[reader.name], frame)
            summary = repeated_draws(arrays, frame, allocation, args.draws, rng)
            sampling.append(
                {"design": name, "documents": sum(allocation.values()), "reader": reader.label(), "metrics": summary}
            )
        print(f"validate: {name} done at {time.monotonic() - started:.0f}s", file=sys.stderr)
    admin = Arrays.of(units[ADMIN], with_take_all)
    allocation = proportional(with_take_all, 400)
    two = [
        simulate_two_phase(
            admin.x["fact"],
            admin.y["fact"],
            with_take_all,
            allocation,
            admin.position,
            scenario,
            args.two_phase_draws,
            args.subset_share,
            args.bootstrap,
            rng,
        )
        for scenario in TWO_PHASE_SCENARIOS
    ]
    print(f"validate: two-phase done at {time.monotonic() - started:.0f}s", file=sys.stderr)
    mentions = _mentions(fixture, build)
    merges = [
        row
        for merges in MERGE_SCENARIOS
        for row in simulate_false_merges(mentions, merges, (600, 1500), args.merge_draws, rng)
    ]
    body = {
        "lock": str(args.lock),
        "lock_sha256": lock.sha256,
        "seed": args.seed,
        "draws": args.draws,
        "take_all_rule": rule.as_dict(),
        "take_all_documents": len(with_take_all.get(TAKE_ALL, ())),
        "two_phase_design_documents": sum(allocation.values()),
        "sampling": sampling,
        "two_phase": two,
        "false_merges": merges,
        "seconds": round(time.monotonic() - started),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "validation.json").write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.out / "validation.md").write_text(validation_markdown(body), encoding="utf-8")
    print(f"validate: wrote {args.out / 'validation.md'} in {body['seconds']}s")
    return 0


def _csv(value: str) -> list[int]:
    return [int(part) for part in value.split(",") if part.strip()]


def _readers(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval.coverage",
        description="Coverage estimates with confidence intervals from a labelled document sample.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def with_lock(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--lock", type=Path, default=DEFAULT_LOCK)
        return p

    def with_rule(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--take-all-rows", type=int, default=DEFAULT_TAKE_ALL_ROWS)
        p.add_argument("--no-take-all", action="store_true")
        return p

    design = with_rule(with_lock(sub.add_parser("design", help="Draw a stratified document sample. Free.")))
    design.add_argument("--total", type=int, default=400)
    design.add_argument("--seed", type=int, default=1)
    design.add_argument("--out", type=Path, required=True)
    design.set_defaults(run=cmd_design)

    validate = with_lock(sub.add_parser("validate", help="Check bias and interval coverage against truth. Free."))
    validate.add_argument("--draws", type=int, default=1000)
    validate.add_argument("--totals", type=_csv, default=[200, 400, 800])
    validate.add_argument("--take-all-rows", type=int, default=DEFAULT_TAKE_ALL_ROWS)
    validate.add_argument("--readers", type=_readers, default=None)
    validate.add_argument("--two-phase-draws", type=int, default=200)
    validate.add_argument("--subset-share", type=float, default=0.25)
    validate.add_argument("--bootstrap", type=int, default=300)
    validate.add_argument("--merge-draws", type=int, default=1000)
    validate.add_argument("--seed", type=int, default=7)
    validate.add_argument("--out", type=Path, required=True)
    validate.set_defaults(run=cmd_validate)

    estimate = with_lock(sub.add_parser("estimate", help="Estimate every rate from a design and its labels. Free."))
    estimate.add_argument("--design", type=Path, required=True)
    estimate.add_argument("--labels", type=Path, action="append", default=None)
    estimate.add_argument("--second-labels", type=Path, action="append", default=None)
    estimate.add_argument("--readers", type=_readers, default=None)
    estimate.add_argument("--seed", type=int, default=7)
    estimate.add_argument("--drop-unlabelled", action="store_true")
    estimate.add_argument("--truth-scope", action="store_true")
    estimate.set_defaults(run=cmd_estimate)

    label = with_lock(
        sub.add_parser("label", help="Write labelling requests and print their cost. Free unless --submit.")
    )
    label.add_argument("--design", type=Path, required=True)
    label.add_argument("--model", default="claude-opus-5-5")
    label.add_argument("--thinking-tokens", type=int, default=DEFAULT_THINKING_TOKENS)
    label.add_argument("--retry-unusable", type=Path, action="append", default=None)
    label.add_argument("--min-max-tokens", type=int, default=16000)
    label.add_argument("--part-rows", type=int, default=LABEL_PART_ROWS)
    label.add_argument("--documents", type=Path, default=None)
    label.add_argument("--effort", choices=[*EFFORTS, "none"], default=DEFAULT_EFFORT)
    label.add_argument("--batch", action="store_true")
    label.add_argument("--max-usd", type=float, default=None)
    label.add_argument("--submit", action="store_true")
    label.add_argument("--api-key-env", default="ANTHROPIC_API_KEY")
    label.add_argument("--out", type=Path, required=True)
    label.set_defaults(run=cmd_label)

    collect = sub.add_parser("label-collect", help="Fetch a submitted batch's results. No new model calls.")
    collect.add_argument("--out", type=Path, required=True)
    collect.add_argument("--api-key-env", default="ANTHROPIC_API_KEY")
    collect.set_defaults(run=cmd_label_collect)

    score = with_lock(sub.add_parser("label-score", help="Score labels against truth. Free."))
    score.add_argument("--labels", type=Path, action="append", required=True)
    score.set_defaults(run=cmd_label_score)

    checks = with_lock(sub.add_parser("merge-checks", help="Draw mention pairs from graph nodes to judge. Free."))
    checks.add_argument("--checks", type=int, default=600)
    checks.add_argument("--seed", type=int, default=1)
    checks.add_argument("--out", type=Path, required=True)
    checks.set_defaults(run=cmd_merge_checks)

    bound = sub.add_parser("merge-bound", help="One-sided Clopper-Pearson bound from judged pair checks. Free.")
    bound.add_argument("--verdicts", type=Path, required=True)
    bound.add_argument("--alpha", type=float, default=0.05)
    bound.set_defaults(run=cmd_merge_bound)

    live = with_lock(sub.add_parser("readers-live", help="Entity existence per reader through graph search. Free."))
    live.add_argument("--design", type=Path, required=True)
    live.add_argument("--readers", type=_readers, default=None)
    live.add_argument("--base-url", default="http://127.0.0.1:8785")
    live.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/stub/instance"))
    live.set_defaults(run=cmd_readers_live)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    args.command_line = "python -m scripts.eval.coverage " + shlex.join(argv)
    try:
        run: Callable[[argparse.Namespace], int] = args.run
        return run(args)
    except (DesignError, LabelRefused, CheckRefused, LockMismatch, CredentialMissing, BuildRefused, ValueError) as exc:
        print(f"coverage: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
