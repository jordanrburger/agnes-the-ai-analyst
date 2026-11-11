from __future__ import annotations

import random
import time
from pathlib import Path
from statistics import median
from typing import Any

import httpx
import yaml

from scripts.eval.checks import connect
from scripts.eval.company_build import (
    await_indexed,
    enable_graph,
    ensure_collections,
    load_fixture,
    provision_company,
    scope_eval_agent,
    upload_documents,
)
from scripts.eval.corpus_gen import load_company, load_jsonl
from scripts.eval.lock import load_lock, verify_lock

INDEX_TIMEOUT_S = 3600.0
PROBES = 40


def _search(base_url: str, token: str, query: str, k: int = 10) -> tuple[float, dict[str, Any]]:
    started = time.monotonic()
    response = httpx.get(
        f"{base_url}/api/collections/search",
        params={"q": query, "k": k},
        headers={"Authorization": f"Bearer {token}"},
        timeout=120.0,
    )
    response.raise_for_status()
    return time.monotonic() - started, response.json()


def _reachable(row: dict[str, Any], body: Any) -> bool:
    hits = body if isinstance(body, list) else body.get("results") or []
    doc = str(row["doc"])
    return any(doc in str(hit.get("filename") or hit.get("path") or "") for hit in hits)


def prove_stack(lock_path: Path, base_url: str, instance_dir: Path) -> dict[str, Any]:
    lock = load_lock(lock_path)
    verify_lock(lock)
    fixture = load_fixture(lock)
    driver, _ = connect(base_url, instance_dir)
    report: dict[str, Any] = {"documents": len(fixture.documents)}

    started = time.monotonic()
    group_ids = provision_company(driver)
    enable_graph(driver)
    collections = ensure_collections(driver, fixture, group_ids)
    scope_eval_agent(driver, lock, collections, group_ids)
    report["provision_s"] = round(time.monotonic() - started, 1)

    started = time.monotonic()
    upload_documents(driver, fixture, collections)
    report["upload_s"] = round(time.monotonic() - started, 1)

    started = time.monotonic()
    await_indexed(driver, fixture, collections, timeout_s=INDEX_TIMEOUT_S)
    report["index_wait_s"] = round(time.monotonic() - started, 1)

    people = driver.people()
    users = {u["email"]: u for u in load_company()["users"]}
    everyone_reader = next(email for email in sorted(users) if email in people)
    token_for = {email: people[email].pat for email in users if email in people}
    rng = random.Random(f"wide-probes:{lock.raw['seed']}")
    facts = [f for f in load_jsonl(lock.file("facts")) if f["audience"] == "Everyone"]
    probes = rng.sample(facts, PROBES)
    timings: list[float] = []
    reached = 0
    retrieval: set[str] = set()
    for fact in probes:
        query = f"{fact['subject_name']} {fact['object_name']}"
        elapsed, body = _search(base_url, token_for[everyone_reader], query)
        timings.append(elapsed)
        reached += _reachable(fact, body)
        if isinstance(body, dict) and body.get("retrieval"):
            retrieval.add(str(body["retrieval"]))
    cases = yaml.safe_load(lock.file("cases").read_text(encoding="utf-8"))
    case_timings = []
    for case in cases:
        elapsed, _ = _search(base_url, token_for[case["asker"]], str(case["question"]))
        case_timings.append(elapsed)
    report |= {
        "search_probes": PROBES,
        "search_median_s": round(median(timings), 3),
        "search_max_s": round(max(timings), 3),
        "probe_primary_document_in_top_10": reached,
        "retrieval": sorted(retrieval),
        "case_question_search_median_s": round(median(case_timings), 3),
        "case_question_search_max_s": round(max(case_timings), 3),
    }
    return report
