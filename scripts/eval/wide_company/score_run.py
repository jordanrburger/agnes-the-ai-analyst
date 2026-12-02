from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


from scripts.eval.lock import load_lock, verify_lock
from scripts.eval.wide_company.layer import lock_cases
from scripts.eval.wide_company.report import ARMS, build_report, render_markdown
from scripts.eval.wide_company.scoring import (
    GRADED_FILE,
    PROVIDER_SCRIPTED,
    GradedStore,
    MixedArms,
    NameIndex,
    ScoreSettings,
    extractor_for,
    grade,
    load_answers,
    planned_calls,
    row_key,
    score_agreement,
)
from scripts.eval.wide_company.world import load_truth

REPORT_MD = "report.md"
REPORT_JSON = "report.json"


class ScoreRefused(RuntimeError):
    pass


@dataclass(frozen=True)
class ScoreRequest:
    lock: Path
    answers: tuple[str, ...]
    out: Path
    provider: str
    max_usd: float
    command: str = ""
    api_key_env: str | None = None
    vertex_project: str | None = None
    vertex_region: str | None = None


def _parse_source(source: str) -> tuple[str, Path, str | None]:
    arm, separator, rest = source.partition("=")
    if not separator or arm not in ARMS:
        raise ScoreRefused(f"{source!r} isn't ARM=PATH, with ARM one of {', '.join(ARMS)}")
    path, _, source_arm = rest.partition("#")
    return arm, Path(path), source_arm or None


def _load_all(sources: Sequence[str], case_ids: set[str]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    for source in sources:
        arm, path, source_arm = _parse_source(source)
        if not path.exists():
            raise ScoreRefused(f"{path} doesn't exist")
        try:
            loaded = load_answers(path, arm, source_arm=source_arm)
        except MixedArms as exc:
            raise ScoreRefused(str(exc)) from exc
        if not loaded:
            raise ScoreRefused(f"{path} holds no answers for arm {arm}")
        by_key |= {row_key(a): a for a in loaded}
    answers = list(by_key.values())
    unknown = sorted({str(a["case_id"]) for a in answers} - case_ids)
    if unknown:
        raise ScoreRefused(f"these answers aren't for this lock's cases: {', '.join(unknown[:5])}")
    return answers


def run_score(request: ScoreRequest) -> dict[str, Any]:
    lock = load_lock(request.lock)
    verify_lock(lock)
    settings = ScoreSettings.from_lock(lock.raw)
    cases = lock_cases(lock)
    by_id = {str(c["id"]): c for c in cases}
    names = NameIndex.from_world(load_truth(lock.file("truth"), int(lock.raw["seed"])))
    answers = _load_all(request.answers, set(by_id))
    store = GradedStore.open(request.out / GRADED_FILE)
    scripted = request.provider == PROVIDER_SCRIPTED
    extracted_by = PROVIDER_SCRIPTED if scripted else settings.judge_model
    first, second, estimate = planned_calls(answers, by_id, store, settings, extracted_by)
    cost = 0.0 if scripted else estimate
    print(
        f"score: command=`{request.command}` answers={len(answers)} extraction_calls={first} second_judge_calls={second} "
        f"provider={request.provider} est=${cost:.2f} cap=${request.max_usd:.2f}",
        file=sys.stderr,
    )
    if cost > request.max_usd:
        raise ScoreRefused(f"the estimate ${cost:.2f} is over the cap ${request.max_usd:.2f}; raise --max-usd")
    provider = PROVIDER_SCRIPTED if not first and not second else request.provider
    kwargs: dict[str, Any] = {
        "api_key_env": request.api_key_env,
        "project": request.vertex_project,
        "region": request.vertex_region,
    }
    extractor = extractor_for(provider, settings.judge_model, **kwargs)
    second_extractor = None
    if settings.second_judge_model:
        second_extractor = extractor_for(provider, settings.second_judge_model, **kwargs)
    rows = grade(answers, by_id, names, store, extractor, second_extractor, settings, extracted_by)
    agreement = score_agreement(rows, by_id, names)
    report = build_report(rows, cases, lock.raw, agreement, cost)
    request.out.mkdir(parents=True, exist_ok=True)
    (request.out / REPORT_JSON).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (request.out / REPORT_MD).write_text(render_markdown(report), encoding="utf-8")
    return {"report": str(request.out / REPORT_MD), "headline": report["headline"], "estimated_score_usd": cost}
