from __future__ import annotations

import argparse
import collections
import csv
import datetime
import json
import os
import sys
import time
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from src.artifacts import search_models
from src.ingest import retrieval as r
from src.ingest.chunking import chunk_text
from src.ingest import embeddings as local_embeddings
from tests.remote import _corpus

MODES = ("lexical-only", "minmax", "raw", "max", "floor0.3")
RERANK_MODES = (
    "raw+rerank",
    "raw+blend0.3",
    "raw+blend0.5",
    "raw+blend0.7",
    "raw+gate+rerank",
    "raw+gate+blend0.5",
    "raw+gate+blend0.7",
)
RERANK_FALLBACKS = collections.Counter()
BULK_RUNS = ((4101, 50), (4303, 50), (5001, 50), (5002, 50), (5003, 50), (5004, 100), (5005, 150))


def reranker_from_env() -> search_models.RerankerConfig | None:
    url = os.environ.get("EVAL_RERANKER_URL", "").strip()
    if not url:
        return None
    key = os.environ.get("EVAL_RERANKER_KEY", "")
    search_models._api_key = lambda: key or None
    search_models._require_allowed = lambda _url: None
    return search_models.RerankerConfig(
        url=url,
        model=os.environ.get("EVAL_RERANKER_MODEL", "Qwen/Qwen3-Reranker-4B"),
        prompt_template=os.environ.get("EVAL_RERANKER_TEMPLATE", "qwen3"),
        timeout_ms=int(os.environ.get("EVAL_RERANKER_TIMEOUT_MS", "5000")),
        top_n=int(os.environ.get("EVAL_RERANKER_TOP_N", "20")),
    )


def remote_embedder():
    url = os.environ.get("EVAL_EMBED_URL", "").strip()
    if not url:
        return local_embeddings.embed_texts, local_embeddings.embed_query
    model = os.environ.get("EVAL_EMBED_MODEL", "BAAI/bge-m3")
    key = os.environ.get("EVAL_EMBED_KEY") or os.environ.get("EVAL_RERANKER_KEY", "")

    def texts(batch: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(batch), 32):
            body = json.dumps({"model": model, "input": batch[i : i + 32]}).encode()
            request = urllib.request.Request(
                url, body, {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
            )
            with urllib.request.urlopen(request, timeout=120) as response:
                out += [d["embedding"] for d in sorted(json.load(response)["data"], key=lambda d: d["index"])]
        return out

    return texts, lambda query: texts([query])[0]


embed_texts, embed_query = remote_embedder()
RERANKER = reranker_from_env()
if RERANKER:
    MODES += RERANK_MODES


def rerank_scores(candidates: list[dict], head: list[int], query: str) -> list[float] | None:
    try:
        return search_models.rerank(
            RERANKER,
            query,
            [candidates[j]["text"][: RERANKER.passage_chars] for j in head],
            time.monotonic() + RERANKER.timeout_ms / 1000,
        )
    except search_models.SearchModelError:
        return None


def reorder(mode: str, order: list[int], fused: list[float], scores: list[float] | None, query: str) -> list[int]:
    gated = "+gate+" in mode
    if scores is None or (gated and r._is_lookup_query(query)):
        return order
    head, tail = order[: len(scores)], order[len(scores) :]
    kind = mode.rsplit("+", 1)[1]
    if kind == "rerank":
        weight = 1.0
    else:
        weight = float(kind.removeprefix("blend"))
    values = r._minmax_normalize([fused[j] for j in head])
    blended = [(1 - weight) * values[i] + weight * scores[i] for i in range(len(head))]
    ranked = sorted(range(len(head)), key=lambda i: (-blended[i], i))
    return [head[i] for i in ranked] + tail


def build_chunks(docs: list[tuple[str, str]]) -> list[dict]:
    chunks = [
        {"id": f"{doc_id}#{c.ordinal}", "file_id": doc_id, "text": c.text}
        for doc_id, text in docs
        for c in chunk_text(text)
    ]
    for chunk, vector in zip(chunks, embed_texts([c["text"] for c in chunks])):
        chunk["embedding"] = list(vector)
    return chunks


def vector_component(mode: str, cosines: list[float]) -> list[float]:
    lo, hi = min(cosines), max(cosines)
    if mode == "minmax":
        return r._minmax_normalize(cosines)
    if mode == "raw":
        return cosines
    if mode == "max":
        return [c / hi if hi else 0.0 for c in cosines]
    if mode.startswith("floor"):
        floor = float(mode.removeprefix("floor"))
        return [(c - lo) / max(hi - lo, floor) for c in cosines]
    raise ValueError(mode)


def ranked_files(chunks: list[dict], query: str, k: int) -> dict[str, tuple[list[str], list[str], str]]:
    q_terms = set(r._tokenize(query))
    candidates = [c for c in chunks if q_terms & r._tokens(c["text"])[1]]
    if not candidates:
        return {mode: ([], [], "low") for mode in MODES}
    lex_norm = r._minmax_normalize(r._lexical_scores(q_terms, [c["text"] for c in candidates]))
    q_vec = embed_query(query)
    cosines = [max(0.0, r._cosine(q_vec, c["embedding"])) for c in candidates]
    distinct = len({c["file_id"] for c in candidates})
    out = {}
    raw_fused = [0.5 * a + 0.5 * b for a, b in zip(lex_norm, cosines)]
    scores = None
    if RERANKER:
        base = sorted(range(len(candidates)), key=lambda j: (-raw_fused[j], candidates[j]["id"]))
        scores = rerank_scores(candidates, base[: RERANKER.top_n], query)
        RERANK_FALLBACKS["queries"] += scores is None
    for mode in MODES:
        if mode == "lexical-only":
            fused = lex_norm
        else:
            fused = [0.5 * a + 0.5 * b for a, b in zip(lex_norm, vector_component(mode.split("+")[0], cosines))]
        order = sorted(range(len(candidates)), key=lambda j: (-fused[j], candidates[j]["id"]))
        if mode in RERANK_MODES:
            order = reorder(mode, order, fused, scores, query)
        all_files = list(dict.fromkeys(candidates[j]["file_id"] for j in order))
        top_files = list(dict.fromkeys(candidates[j]["file_id"] for j in order[:k]))
        out[mode] = (top_files, all_files, r._confidence([fused[j] for j in order], distinct))
    return out


def score(chunks: list[dict], queries: list[dict]) -> dict:
    stats: dict = collections.defaultdict(collections.Counter)
    for q in queries:
        for mode, (top_files, all_files, confidence) in ranked_files(chunks, q["q"], 10).items():
            rank = all_files.index(q["doc"]) + 1 if q["doc"] in all_files else None
            s = stats[(q["kind"], mode)]
            s["n"] += 1
            s["hit@1"] += bool(top_files) and top_files[0] == q["doc"]
            s["hit@10"] += q["doc"] in top_files
            s["candidate"] += q["doc"] in all_files
            s["rr"] += 1 / rank if rank else 0
            s[f"confidence:{confidence}"] += 1
    return stats


CSV_FIELDS = ("date", "time", "label", "set", "kind", "mode", "n", "hit1", "hit10", "mrr", "candidates")


def append_rows(path: Path, label: str, title: str, stats: dict) -> None:
    now = datetime.datetime.now(datetime.timezone.utc)
    fresh = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if fresh:
            writer.writerow(CSV_FIELDS)
        for (kind, mode), s in sorted(stats.items(), key=lambda kv: (kv[0][0], MODES.index(kv[0][1]))):
            n = s["n"]
            row = [now.date(), now.strftime("%H:%M"), label, title, kind, mode, n]
            writer.writerow(row + [s["hit@1"], s["hit@10"], round(s["rr"] / n, 4), s["candidate"]])


def report(title: str, stats: dict, rows: tuple[Path, str] | None = None) -> None:
    if RERANKER:
        print(f"re-ranker fell back to the fused order for {RERANK_FALLBACKS['queries']} queries so far")
    if rows is not None:
        label = f"{rows[1]} [re-ranker fallbacks: {RERANK_FALLBACKS['queries']}]" if RERANKER else rows[1]
        append_rows(rows[0], label, title, stats)
    print(f"\n## {title}")
    print(f"{'kind':12s} {'mode':13s} {'hit@1':>8s} {'hit@10':>8s} {'fileMRR':>7s} {'cand':>8s}  high/medium/low")
    for (kind, mode), s in sorted(stats.items(), key=lambda kv: (kv[0][0], MODES.index(kv[0][1]))):
        n = s["n"]
        conf = "/".join(str(s[f"confidence:{c}"]) for c in ("high", "medium", "low"))
        print(
            f"{kind:12s} {mode:13s} {s['hit@1']:>4}/{n:<3} {s['hit@10']:>4}/{n:<3} {s['rr'] / n:7.3f} {s['candidate']:>4}/{n:<3}  {conf}"
        )


def _queries_path(name: str) -> Path:
    given = Path(name)
    return given if given.is_file() else Path(__file__).parent / name


def halvorsen(corpus_repo: Path, queries_file: str, rows: tuple[Path, str] | None = None) -> None:
    prose = sorted((corpus_repo / "source" / "prose").glob("*.md"))
    chunks = build_chunks([(p.stem, p.read_text(encoding="utf-8")) for p in prose])
    queries = json.loads(_queries_path(queries_file).read_text(encoding="utf-8"))
    report(
        f"Halvorsen prose: {len(prose)} docs, {len(queries)} queries ({Path(queries_file).name})",
        score(chunks, queries),
        rows,
    )


def bulk(rows: tuple[Path, str] | None = None) -> None:
    total: dict = collections.defaultdict(collections.Counter)
    with tempfile.TemporaryDirectory() as tmp:
        for seed, count in BULK_RUNS:
            paths = _corpus.bulk_documents(Path(tmp) / str(seed), count, seed=seed)
            chunks = build_chunks([(p.name, p.read_text(encoding="utf-8")) for p in paths])
            queries = []
            for p in paths:
                token = f"BULK-{seed}X{int(p.stem.split('-')[2]):05d}"
                queries.append({"doc": p.name, "kind": "identifier", "q": token})
                queries.append(
                    {"doc": p.name, "kind": "question", "q": f"How many units does bulk record {token} list?"}
                )
            for key, counter in score(chunks, queries).items():
                total[key].update(counter)
    report(f"Bulk uploads from tests/remote: {sum(c for _s, c in BULK_RUNS)} docs", total, rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare hybrid-search fusion variants (ADR 0015).")
    parser.add_argument("--halvorsen", type=Path, help="checkout of keboola/agnes-sharepoint-corpus")
    parser.add_argument(
        "--queries",
        default=None,
        help="a query set: halvorsen-queries.json (default), halvorsen-queries-cs.json, halvorsen-queries-sk.json "
        "or the path of a file of the same shape, such as the held-out file of a split",
    )
    parser.add_argument("--csv", type=Path, help="append one row per kind and variant to this run table")
    parser.add_argument(
        "--label", default="", help="what this run is, for the run table (model path, host, time of day)"
    )
    parser.add_argument("--skip-bulk", action="store_true")
    args = parser.parse_args()
    if args.queries and not args.halvorsen:
        parser.error("--queries selects a Halvorsen query set and needs --halvorsen")
    rows = (args.csv, args.label) if args.csv else None
    if args.halvorsen:
        halvorsen(args.halvorsen, args.queries or "halvorsen-queries.json", rows)
    if not args.skip_bulk:
        bulk(rows)


if __name__ == "__main__":
    main()
