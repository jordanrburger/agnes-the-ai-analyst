from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

from scripts.bench_memory import agnes, cbb_data
from scripts.bench_memory.cbb_corpus import COMPANY, Tier

PEOPLE_FILE = "cbb_people.json"
REVIEWER = "reviewer@outfitters.example"
CURATORS_GROUP = "Memory curators"
BASELINE_SUFFIX = "+baseline"
FACETS_BUSY = "a facets pass is already running"
DATA_COLLECTION = "Example Outfitters data"
JOB_TERMINAL = ("done", "failed", "dead", "cancelled")
OPEN_PROPOSALS = ("drafted", "evaluating", "unverified", "verified")
CHECKING = ("drafted", "evaluating")
SIGNAL_PAGE = 200
CHECK_JOB = "corporate-memory-check"


class IngestFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class Person:
    email: str
    user_id: str
    pat: str
    agent_id: str


def baseline_email(email: str) -> str:
    local, domain = email.split("@", 1)
    return f"{local}{BASELINE_SUFFIX}@{domain}"


class Driver:
    def __init__(self, base_url: str, admin_token: str, instance_dir: Path) -> None:
        self.admin = agnes.Admin(base_url, admin_token)
        self.instance_dir = instance_dir

    def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.admin.request(method, path, **kwargs)
        return response.json() if response.content else None

    def instance_fingerprint(self) -> str:
        return hashlib.sha256(self.admin.token.encode()).hexdigest()[:16]

    def configure(self, sections: dict[str, dict[str, Any]]) -> None:
        self.call("POST", "/api/admin/server-config", json={"sections": sections})

    def people(self) -> dict[str, Person]:
        path = self.instance_dir / PEOPLE_FILE
        if not path.exists():
            return {}
        return {row["email"]: Person(**row) for row in json.loads(path.read_text())}

    def _save_people(self, people: dict[str, Person]) -> None:
        path = self.instance_dir / PEOPLE_FILE
        path.write_text(json.dumps([asdict(p) for p in people.values()], indent=2))
        path.chmod(0o600)

    def provision_people(self, wanted: list[tuple[str, str]]) -> dict[str, Person]:
        people = self.people()
        for email, name in wanted:
            if email in people:
                continue
            user_id, pat = self.admin.person(email, name)
            people[email] = Person(email=email, user_id=user_id, pat=pat, agent_id=self.admin.default_agent(pat))
            self._save_people(people)
            time.sleep(7)
        return people

    def groups(self) -> dict[str, str]:
        body = self.call("GET", "/api/admin/groups")
        rows = body if isinstance(body, list) else body.get("groups", [])
        return {str(g["name"]): str(g["id"]) for g in rows}

    def ensure_group(self, name: str) -> str:
        existing = self.groups()
        if name in existing:
            return existing[name]
        return str(self.call("POST", "/api/admin/groups", json={"name": name})["id"])

    def add_member(self, group_id: str, email: str) -> None:
        members = {m.get("email") for m in self.call("GET", f"/api/admin/groups/{group_id}/members")}
        if email not in members:
            self.call("POST", f"/api/admin/groups/{group_id}/members", json={"email": email})

    def grant(self, group_id: str, resource_type: str, resource_id: str) -> None:
        existing = self.call("GET", "/api/admin/grants", params={"group_id": group_id})
        rows = existing if isinstance(existing, list) else existing.get("grants", [])
        if any(r.get("resource_type") == resource_type and r.get("resource_id") == resource_id for r in rows):
            return
        body = {"group_id": group_id, "resource_type": resource_type, "resource_id": resource_id}
        self.call("POST", "/api/admin/grants", json=body)

    def ensure_domain(self, slug: str, description: str) -> str:
        for row in self.call("GET", "/api/admin/memory-domains"):
            if row["slug"] == slug:
                if row.get("description") != description:
                    self.call("PUT", f"/api/admin/memory-domains/{row['id']}", json={"description": description})
                return str(row["id"])
        body = {"name": slug.capitalize(), "slug": slug, "description": description}
        return str(self.call("POST", "/api/admin/memory-domains", json=body)["id"])

    def provision_company(self, tier: Tier) -> dict[str, Any]:
        users = [(u["email"], u["name"]) for u in tier.corpus.company.users]
        twins = [(baseline_email(email), f"{name} (baseline)") for email, name in users]
        people = self.provision_people([*users, *twins, (REVIEWER, "Memory Reviewer")])
        group_ids = {g["name"]: self.ensure_group(g["name"]) for g in tier.corpus.company.groups}
        for user in tier.corpus.company.users:
            for group in user.get("groups") or []:
                self.add_member(group_ids[group], user["email"])
                self.add_member(group_ids[group], baseline_email(user["email"]))
        descriptions = tier.company.get("domain_descriptions") or {}
        domain_ids = {
            slug: self.ensure_domain(slug, descriptions.get(slug, slug)) for slug in tier.corpus.company.domains
        }
        everyone = self.groups()["Everyone"]
        self.grant(everyone, "memory_domain", domain_ids[COMPANY])
        for name, group_id in group_ids.items():
            if name.lower() in domain_ids:
                self.grant(group_id, "memory_domain", domain_ids[name.lower()])
        curators = self.ensure_group(CURATORS_GROUP)
        self.add_member(curators, REVIEWER)
        for domain_id in domain_ids.values():
            self.grant(curators, "memory_domain_curation", domain_id)
        for slug, owners in (tier.company.get("decision_rights") or {}).items():
            for name in owners:
                self.grant(group_ids[name], "decision_domain", domain_ids[slug])
        packages, tables = self.provision_data(tier, group_ids)
        return {
            "people": sorted(people),
            "groups": group_ids,
            "domains": domain_ids,
            "curators_group": curators,
            "packages": packages,
            "tables": tables,
        }

    def _collection(self) -> str:
        body = self.call("GET", "/api/collections")
        rows = body if isinstance(body, list) else body.get("collections", body.get("items", []))
        for row in rows:
            if row.get("name") == DATA_COLLECTION:
                return str(row["id"])
        return str(self.call("POST", "/api/collections", json={"name": DATA_COLLECTION})["id"])

    def _collection_tables(self, collection_id: str) -> dict[str, str]:
        body = self.call("GET", "/api/admin/registry")
        rows = body.get("tables", []) if isinstance(body, dict) else body
        prefix = f"collection_{collection_id}_"
        return {
            str(r["id"])[len(prefix) :].rsplit("_", 1)[0]: str(r["id"])
            for r in rows
            if r.get("bucket") == collection_id and str(r["id"]).startswith(prefix)
        }

    def provision_data(
        self, tier: Tier, group_ids: dict[str, str], timeout_s: float = 300.0
    ) -> tuple[dict[str, str], dict[str, str]]:
        collection_id = self._collection()
        datasets = list(tier.corpus.company.datasets)
        seed = int(tier.company.get("data_seed") or 0)
        tables = self._collection_tables(collection_id)
        missing = [d for d in datasets if d not in tables]
        if missing:
            files = [("files", (f"{d}.csv", cbb_data.generate(d, seed).encode(), "text/csv")) for d in missing]
            data = {"paths": [f"{d}.csv" for d in missing]}
            self.admin.request("POST", f"/api/collections/{collection_id}/files", files=files, data=data, timeout=120)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            tables = self._collection_tables(collection_id)
            if all(d in tables for d in datasets):
                break
            time.sleep(5)
        else:
            raise IngestFailed(f"datasets not registered in time: {sorted(set(datasets) - set(tables))}")
        packages = {}
        existing = {p["slug"]: str(p["id"]) for p in self.call("GET", "/api/admin/data-packages")}
        for dataset in datasets:
            slug = f"outfitters-{dataset.replace('_', '-')}"
            if slug not in existing:
                body = {"name": f"Example Outfitters {dataset}", "slug": slug, "description": f"The {dataset} table."}
                existing[slug] = str(self.call("POST", "/api/admin/data-packages", json=body)["id"])
            packages[dataset] = existing[slug]
            self.call("POST", f"/api/admin/data-packages/{existing[slug]}/tables", json={"table_id": tables[dataset]})
        for group in tier.corpus.company.groups:
            for dataset in group.get("reads") or []:
                self.grant(group_ids[group["name"]], "data_package", packages[dataset])
        return packages, {d: tables[d] for d in datasets}

    def upload(self, person: Person, conversation_id: str, path: Path) -> None:
        files = {"file": (f"{conversation_id}.jsonl", path.read_bytes(), "application/x-ndjson")}
        self.admin.request("POST", "/api/upload/sessions", token=person.pat, files=files)

    def state_note(self, person: Person, text: str) -> dict:
        body = {"content": text, "scope": "organization"}
        return dict(self.admin.request("POST", "/api/me/memory/notes", token=person.pat, json=body).json())

    def _direct(self, wanted: Callable[[dict], bool], what: str) -> dict | None:
        from src.repositories.memory_signals_pg import EXPLICIT_SIGNAL_KIND

        body = self.call("GET", "/api/memory/signals", params={"limit": SIGNAL_PAGE, "kind": EXPLICIT_SIGNAL_KIND})
        found = next((row for row in body["signals"] if wanted(row)), None)
        if found is None and len(body["signals"]) >= SIGNAL_PAGE:
            raise IngestFailed(f"{what} is not on the first {SIGNAL_PAGE} {EXPLICIT_SIGNAL_KIND} signals")
        return found

    def direct_signal(self, signal_id: str) -> dict | None:
        return self._direct(lambda row: row["id"] == signal_id, f"signal {signal_id}")

    def stated_signal(self, user_id: str, text: str) -> dict | None:
        from src.repositories.improvement_proposals_pg import normalise_statement
        from src.repositories.memory_signals_pg import ORIGIN_EXPLICIT_CAPTURE

        wanted = normalise_statement(text)
        return self._direct(
            lambda row: (
                row.get("origin") == ORIGIN_EXPLICIT_CAPTURE
                and row.get("user_id") == user_id
                and normalise_statement(row.get("statement")) == wanted
            ),
            f"{user_id}'s stated note",
        )

    def drain_session_analysis(self, *, busy_wait_s: float = 10.0, max_calls: int = 200) -> list[dict]:
        batches: list[dict] = []
        for _ in range(max_calls):
            body = self.call("POST", "/api/admin/session-analysis/run", params={"corpus": "analyst"}, timeout=1800)
            entry = next((d for d in body.get("detail") or [] if d.get("corpus") == "analyst"), None)
            if entry is None:
                raise IngestFailed(f"session analysis answered without an analyst batch: {body}")
            stats = entry.get("stats")
            if stats is None:
                if entry.get("reason") == FACETS_BUSY:
                    time.sleep(busy_wait_s)
                    continue
                raise IngestFailed(f"session analysis did not run: {entry.get('reason')}")
            batches.append(stats)
            if int(stats.get("errors") or 0) > 0:
                raise IngestFailed(f"session analysis reported errors: {stats}")
            if not int(stats.get("capped") or 0):
                return batches
        raise IngestFailed(f"session analysis still capped after {max_calls} calls")

    def has_facets(self, thread_id: str) -> bool:
        try:
            self.call("GET", f"/api/admin/session-analysis/facets/analyst/{thread_id}/extraction")
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return False
            raise
        return True

    def run_job(self, kind: str, payload: dict | None = None, *, timeout_s: float = 900.0) -> dict:
        job = self.call("POST", "/api/jobs", json={"kind": kind, "payload": payload or {}})["job"]
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            job = self.call("GET", f"/api/jobs/{job['id']}")["job"]
            if job["status"] in JOB_TERMINAL:
                return job
            time.sleep(5)
        raise IngestFailed(f"job {kind} {job['id']} still {job['status']} after {timeout_s:.0f}s")

    def proposals(self, *, status: str | None = None, target_kind: str = "memory") -> list[dict]:
        params: dict[str, Any] = {"limit": 200, "target_kind": target_kind}
        if status:
            params["status"] = status
        return list(self.call("GET", "/api/memory/proposals", params=params)["proposals"])

    def proposal(self, proposal_id: str) -> dict:
        return dict(self.call("GET", f"/api/memory/proposals/{proposal_id}"))

    def decide(self, proposal_id: str, body: dict, *, token: str | None = None) -> dict:
        return dict(self.admin.request("PATCH", f"/api/memory/proposals/{proposal_id}", token=token, json=body).json())

    def bundle_items(self, person: Person) -> list[dict]:
        body = self.admin.request("GET", "/api/memory/bundle", token=person.pat).json()
        return [{"id": i["id"], "revision": i.get("revision")} for i in body.get("approved") or []]

    def messages(self, person: Person, session_id: str) -> list[dict]:
        return list(self.admin.request("GET", f"/api/chat/sessions/{session_id}/messages", token=person.pat).json())

    def item(self, item_id: str) -> dict:
        return dict(self.call("GET", f"/api/memory/items/{item_id}"))

    def items(self, status: str | None = None) -> list[dict]:
        params: dict[str, Any] = {"limit": 200}
        if status:
            params["status"] = status
        return list(self.call("GET", "/api/memory/items", params=params)["items"])

    def _checking(self) -> dict[str, str]:
        return {p["id"]: str(p.get("status")) for status in CHECKING for p in self.proposals(status=status)}

    def _active_check_jobs(self) -> list[str]:
        return [
            job["id"]
            for status in ("queued", "running")
            for job in self.call("GET", "/api/jobs", params={"kind": CHECK_JOB, "status": status})["jobs"]
        ]

    def _job_status(self, job_id: str) -> str | None:
        try:
            return str(self.call("GET", f"/api/jobs/{job_id}")["job"]["status"])
        except httpx.TransportError:
            return None

    def _wait_job(self, job_id: str, deadline: float) -> None:
        while time.monotonic() < deadline:
            if self._job_status(job_id) in JOB_TERMINAL:
                return
            time.sleep(10)

    def wait_for_checks(self, *, timeout_s: float, stall_ticks: int = 2) -> list[str]:
        deadline = time.monotonic() + timeout_s
        stalled = 0
        waiting = self._checking()
        while waiting and time.monotonic() < deadline and stalled < stall_ticks:
            active = self._active_check_jobs()
            if active:
                for job_id in active:
                    self._wait_job(job_id, deadline)
            else:
                self.run_job(CHECK_JOB, timeout_s=max(60.0, deadline - time.monotonic()))
            after = self._checking()
            stalled = stalled + 1 if after == waiting and not active else 0
            waiting = after
        return sorted(waiting)

    def signals(self) -> dict[str, list[dict]]:
        from src.session_analysis.signals import SIGNAL_KINDS

        rows = []
        for kind in SIGNAL_KINDS:
            body = self.call("GET", "/api/memory/signals", params={"limit": SIGNAL_PAGE, "kind": kind})
            if int((body.get("counts") or {}).get(kind) or 0) > len(body["signals"]):
                raise IngestFailed(f"more than {SIGNAL_PAGE} {kind} signals; the signals API cannot page further")
            rows += body["signals"]
        out: dict[str, list[dict]] = {}
        for row in sorted(rows, key=lambda r: (r["thread_id"], r["signal_ordinal"])):
            out.setdefault(row["thread_id"], []).append(
                {
                    "kind": row["signal_kind"],
                    "subject": row["subject"],
                    "statement": row["statement"],
                    "audience_hint": row.get("audience_hint"),
                    "origin": row.get("origin"),
                }
            )
        return out

    def instance_cost(self) -> float:
        body = self.call("GET", "/api/admin/telemetry/llm-cost", params={"window": "all", "by": "workload"})
        return sum(float(g.get("cost_usd") or 0) for g in body.get("groups", []))

    def costs_by_workload(self) -> dict[str, float]:
        body = self.call("GET", "/api/admin/telemetry/llm-cost", params={"window": "all", "by": "workload"})
        return {str(g.get("key")): float(g.get("cost_usd") or 0) for g in body.get("groups", [])}


def capture_status(thread_id: str, *, source: str = "analyst") -> str | None:
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.models.memory_signals import MemorySignalCapture
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    table = MemorySignalCapture.__table__
    stmt = sa.select(table.c.status).where(
        table.c.source == source,
        table.c.thread_id == thread_id,
        table.c.prompt_version == SIGNALS_PROMPT_VERSION,
    )
    with get_engine().connect() as conn:
        row = conn.execute(stmt).first()
    return None if row is None else str(row.status)
