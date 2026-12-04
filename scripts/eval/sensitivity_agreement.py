"""Compare the decision model with the stored built-in sensitivity ratings before switching the scorer.

Run inside the app container: python -m scripts.eval.sensitivity_agreement --out /tmp/agreement.json
Scores the pieces of recently rated sessions with the decision model and writes the score pairs and the
agreement per category. The output holds numbers only, never session text or ids.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.session_sensitivity.builtin import SHARE_CUTOFF, aggregate, chunk_layout, decision_model_scores
from src.session_sensitivity.policy import BuiltinCategory, SensitivityConfig

WORKERS = 4
PAGE = 200


def _chunk_yes(category: BuiltinCategory, score: float) -> bool:
    return score >= (SHARE_CUTOFF if category.aggregate == "share" else category.threshold)


def _rated(repo: Any, scan: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    offset = 0
    while len(found) < scan:
        _total, rows = repo.ratings_page(user_id=None, limit=PAGE, offset=offset)
        if not rows:
            break
        found.extend(r for r in rows if r.get("provider") == "builtin" and r.get("status") == "ok")
        offset += PAGE
    return found[:scan]


def _pieces(row: dict[str, Any], repo: Any, config: SensitivityConfig) -> list[dict[str, Any]] | None:
    from app.worker.kinds_session_sensitivity import _source_events

    stored = [
        c
        for c in repo.chunk_details(row["source"], row["thread_id"])
        if isinstance((c.get("details") or {}).get("scores"), dict)
        and not str((c.get("details") or {}).get("model") or "").startswith("decision_model/")
    ]
    if not stored:
        return None
    events, _raw = _source_events(row)
    texts = {hashlib.sha256(t.encode()).hexdigest(): t for t, _c in chunk_layout(events, config.seal_chars)}
    pieces = [{"chars": int(c["chars"]), "llm": c["details"]["scores"], "text": texts.get(c["sha256"])} for c in stored]
    return pieces if all(p["text"] is not None for p in pieces) else None


def _summary(sessions: list[dict[str, Any]], config: SensitivityConfig) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, category in config.builtin_categories.items():
        chunk: Counter[tuple[bool, bool]] = Counter()
        session: Counter[tuple[bool, bool]] = Counter()
        for s in sessions:
            for p in s["pieces"]:
                if p.get("kev") is None:
                    continue
                chunk[(_chunk_yes(category, p["llm"][name]), _chunk_yes(category, p["kev"][name]))] += 1
            if all(p.get("kev") is not None for p in s["pieces"]):
                llm = aggregate([(p["chars"], p["llm"]) for p in s["pieces"]], {name: category})
                kev = aggregate([(p["chars"], p["kev"]) for p in s["pieces"]], {name: category})
                if llm and kev:
                    session[(llm[name].decision == "yes", kev[name].decision == "yes")] += 1
        out[name] = {
            level: {
                "both_yes": counts[(True, True)],
                "llm_only": counts[(True, False)],
                "kev_only": counts[(False, True)],
                "both_no": counts[(False, False)],
            }
            for level, counts in (("pieces", chunk), ("sessions", session))
        }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scan", type=int, default=1500, help="newest rated sessions to look at")
    parser.add_argument("--pieces", type=int, default=800, help="pieces to score besides those of flagged sessions")
    parser.add_argument("--out", help="write the JSON here instead of stdout")
    args = parser.parse_args()

    from app.instance_config import get_session_sensitivity_config
    from src.repositories import session_classification_repo

    config = get_session_sensitivity_config()
    if config is None:
        raise SystemExit("session sensitivity is off on this instance")
    repo = session_classification_repo()
    flagged: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for row in _rated(repo, args.scan):
        try:
            pieces = _pieces(row, repo, config)
        except Exception as exc:
            print(f"skipped a session: {type(exc).__name__}", file=sys.stderr)
            continue
        if not pieces:
            continue
        yes = any(
            _chunk_yes(category, float(p["llm"].get(name, 0)))
            for p in pieces
            for name, category in config.builtin_categories.items()
        ) or any((v or {}).get("decision") == "yes" for v in (row.get("categories") or {}).values())
        (flagged if yes else others).append({"flagged": yes, "pieces": pieces})
    random.Random(7).shuffle(others)
    chosen = list(flagged)
    budget = args.pieces
    for s in others:
        if budget <= 0:
            break
        chosen.append(s)
        budget -= len(s["pieces"])
    work = [p for s in chosen for p in s["pieces"]]
    print(f"scoring {len(work)} pieces of {len(chosen)} sessions ({len(flagged)} flagged)", file=sys.stderr)

    def one(piece: dict[str, Any]) -> None:
        try:
            piece["kev"] = decision_model_scores(config.builtin_categories, piece["text"])
        except Exception as exc:
            piece["kev"] = None
            piece["error"] = getattr(exc, "code", type(exc).__name__)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(one, work))
    for p in work:
        del p["text"]
    result = {
        "categories": {
            name: {"threshold": c.threshold, "aggregate": c.aggregate} for name, c in config.builtin_categories.items()
        },
        "questions_version": config.builtin_questions_version,
        "errors": dict(Counter(p["error"] for p in work if p.get("error"))),
        "summary": _summary(chosen, config),
        "sessions": [{"flagged": s["flagged"], "pieces": s["pieces"]} for s in chosen],
    }
    text = json.dumps(result)
    if args.out:
        with open(args.out, "w") as handle:
            handle.write(text)
    else:
        print(text)
    print(json.dumps(result["summary"], indent=1), file=sys.stderr)


if __name__ == "__main__":
    main()
