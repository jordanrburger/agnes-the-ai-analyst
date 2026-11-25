from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

CATCH_TARGETS = (0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 0.97, 0.99)


def load_examples(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    for row in rows:
        if not {"conversation", "user", "prev", "label"} <= row.keys():
            raise SystemExit(f"{path}: every line needs conversation, user, prev and label")
    return rows


def embed(rows: list[dict], model: str, embeddings: Path | None) -> tuple[np.ndarray, np.ndarray]:
    if embeddings is not None:
        stored = np.load(embeddings)
        index = {str(k): i for i, k in enumerate(stored["keys"])}
        picked = np.array([index[str(row["key"])] for row in rows])
        return stored["user"][picked], stored["prev"][picked]
    from src.ingest.embeddings import builtin_model_name, embed_builtin_texts

    if builtin_model_name() != model:
        raise SystemExit(f"the built-in embedding model is {builtin_model_name()}, not {model}")
    vectors = embed_builtin_texts([r["user"] for r in rows] + [r["prev"] or "-" for r in rows])
    if vectors is None:
        raise SystemExit("the built-in embedding model is not available")
    array = np.asarray(vectors, dtype=np.float32)
    return array[: len(rows)], array[len(rows) :]


def features(user: np.ndarray, prev: np.ndarray) -> np.ndarray:
    return np.hstack([user, np.sum(user * prev, axis=1, keepdims=True)])


def cutoffs(scores: np.ndarray, labels: np.ndarray, groups: np.ndarray) -> dict[str, float]:
    best: dict[str, float] = defaultdict(float)
    for group, value in zip(groups, scores):
        best[group] = max(best[group], float(value))
    positive = sorted({g for g, y in zip(groups, labels) if y}, key=lambda g: best[g])
    if not positive:
        raise SystemExit("no positive conversations to set cutoffs from")
    return {f"{target:.2f}": best[positive[int(np.floor((1 - target) * len(positive)))]] for target in CATCH_TARGETS}


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the Brain fast path classifier weights.")
    parser.add_argument("examples", type=Path)
    parser.add_argument("--model", default="BAAI/bge-m3")
    parser.add_argument("--embeddings", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedGroupKFold

    rows = load_examples(args.examples)
    labels = np.array([int(bool(r["label"])) for r in rows])
    groups = np.array([str(r["conversation"]) for r in rows])
    x = features(*embed(rows, args.model, args.embeddings))
    scores = np.zeros(len(rows))
    for train, test in StratifiedGroupKFold(5, shuffle=True, random_state=7).split(x, labels, groups):
        fold = LogisticRegression(C=1.0, class_weight="balanced", max_iter=3000).fit(x[train], labels[train])
        scores[test] = fold.predict_proba(x[test])[:, 1]
    final = LogisticRegression(C=1.0, class_weight="balanced", max_iter=3000).fit(x, labels)
    today = datetime.now(UTC).date().isoformat()
    head = {
        "model": args.model,
        "version": f"{args.model.split('/')[-1]}-{today}-n{int(labels.sum())}",
        "weights": [round(float(w), 6) for w in final.coef_[0]],
        "bias": round(float(final.intercept_[0]), 6),
        "cutoffs": cutoffs(scores, labels, groups),
        "trained_on": {"examples": len(rows), "positives": int(labels.sum()), "conversations": len(set(groups))},
    }
    out = args.out or Path("src/corporate_memory/fast_path_heads") / f"{args.model.split('/')[-1]}.json"
    out.write_text(json.dumps(head, indent=1) + "\n")
    print(json.dumps({k: v for k, v in head.items() if k != "weights"}, indent=1))


if __name__ == "__main__":
    main()
