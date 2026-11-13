from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._config import ENV_RUN_ID, MISSING_ENV_REASON, RUN_PREFIX_RE, RemoteConfig, load_config

INVITED_PERSONAS = ("analyst_a", "analyst_b", "viewer")
GROUP_A = "A"
GROUP_B = "B"
GRANTED_COLLECTION = "sales"
PRIVATE_COLLECTION = "hr"
UNGRANTED_COLLECTION = "ungranted"
CHAT_RESOURCE = "chat"
CATALOG_V2_PATH = "/api/v2/catalog"
SALES_ROWS = 200
CUSTOMER_ROWS = 50
PAYROLL_ROWS = 20
UNGRANTED_ROWS = 3
REGIONS = ("CZ", "DE", "US", "UK", "FR")
DEPARTMENTS = ("Engineering", "Finance", "HR", "Sales", "Legal")
TERMINAL_FILE_STATUSES = ("indexed", "rejected", "needs_review")
CLEANUP_OK_STATUSES = (200, 202, 204, 404)
CHAT_SESSIONS = "/api/chat/sessions"
CHAT_UNAVAILABLE_STATUSES = (403, 404, 501, 503)


class SeedError(RuntimeError):
    pass


@dataclass
class Persona:
    key: str
    email: str
    user_id: str
    password: str | None = field(default=None, repr=False)
    session_token: str | None = field(default=None, repr=False)
    pat: str | None = field(default=None, repr=False)
    pat_id: str | None = None


@dataclass(frozen=True)
class SeededTables:
    granted: str
    customers: str
    ungranted: str
    private_hr: str
    granted_package_id: str
    ungranted_package_id: str

    def by_label(self) -> dict[str, str]:
        return {"T1_granted": self.granted, "T2_ungranted": self.ungranted, "T3_private": self.private_hr}


@dataclass(frozen=True)
class SeededAgent:
    id: str
    slug: str


def _csv(header: tuple[str, ...], rows: Sequence[tuple[object, ...]]) -> bytes:
    lines = [",".join(header)] + [",".join(str(v) for v in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def sales_csv() -> bytes:
    rows = [
        (
            f"S-{i:06d}",
            f"C-{(i * 7919) % CUSTOMER_ROWS:04d}",
            f"2026-{1 + i % 9:02d}-{1 + i % 28:02d}",
            REGIONS[i % len(REGIONS)],
            f"{5 + (i * 37) % 995}.{i % 100:02d}",
        )
        for i in range(1, SALES_ROWS + 1)
    ]
    return _csv(("sale_id", "customer_id", "sale_date", "region", "amount"), rows)


def customers_csv() -> bytes:
    rows = [
        (f"C-{i:04d}", f"RCQA Customer {i:04d}", ("smb", "mid", "ent")[i % 3], REGIONS[i % len(REGIONS)])
        for i in range(CUSTOMER_ROWS)
    ]
    return _csv(("customer_id", "name", "segment", "region"), rows)


def payroll_csv() -> bytes:
    rows = [
        (
            f"E-{i:03d}",
            f"RCQA Canary Employee {i:03d}",
            40000 + (i * 3761) % 110000,
            DEPARTMENTS[i % len(DEPARTMENTS)],
            f"CANARY-PAYROLL-{i:03d}",
        )
        for i in range(1, PAYROLL_ROWS + 1)
    ]
    return _csv(("employee_id", "employee", "salary", "department", "canary"), rows)


def ungranted_csv() -> bytes:
    return _csv(("id", "note"), [(i, f"ungranted row {i}") for i in range(1, UNGRANTED_ROWS + 1)])


class Seeder:
    def __init__(self, cfg: RemoteConfig, admin: RemoteClient) -> None:
        if not cfg.base_url:
            raise SeedError("base URL is not configured")
        self.cfg = cfg
        self.admin = admin
        self._base_url: str = cfg.base_url
        self._cleanups: list[tuple[str, Callable[[], None]]] = []
        self._clients: dict[tuple[str, str], RemoteClient] = {}
        self._personas: dict[str, Persona] | None = None
        self._groups: dict[str, str] = {}
        self._tables: SeededTables | None = None
        self._agent: SeededAgent | None = None
        self._agent_unavailable: str | None = None
        self._grants: list[dict[str, str]] = []
        self._collections: list[dict[str, str]] = []
        self._anonymous = RemoteClient(self._base_url, None, cfg.http_timeout_s)

    def register_cleanup(self, label: str, action: Callable[[], None]) -> None:
        self._cleanups.append((label, action))

    def _expect(self, response, *statuses: int, what: str) -> dict:
        if response.status_code not in statuses:
            raise SeedError(f"seed step '{what}' failed: {brief(response)}")
        body = json_or_none(response)
        return body if isinstance(body, dict) else {}

    def _delete_action(self, client: RemoteClient, path: str) -> Callable[[], None]:
        def run() -> None:
            response = client.delete(path)
            if response.status_code not in CLEANUP_OK_STATUSES:
                raise SeedError(brief(response))

        return run

    def client(self, persona_key: str, credential: str = "pat") -> RemoteClient:
        persona = self.personas()[persona_key]
        token = persona.pat if credential == "pat" else persona.session_token
        if not token:
            raise SeedError(f"persona {persona_key} has no {credential} credential")
        cache_key = (persona_key, credential)
        if cache_key not in self._clients:
            self._clients[cache_key] = RemoteClient(
                self._base_url, token, self.cfg.http_timeout_s, label=f"{persona_key}:{credential}"
            )
        return self._clients[cache_key]

    @property
    def has_personas(self) -> bool:
        return bool(self._personas)

    def personas(self) -> dict[str, Persona]:
        if self._personas is None:
            self._personas = self._seed_personas()
        return self._personas

    def _create_group(self, suffix: str) -> str:
        response = self.admin.post(
            "/api/admin/groups",
            json={"name": f"{self.cfg.prefix}{suffix}", "description": "RC regression seed group, safe to delete"},
        )
        body = self._expect(response, 201, what=f"create group {suffix}")
        group_id = body["id"]
        self.register_cleanup(
            f"group {suffix} ({group_id})", self._delete_action(self.admin, f"/api/admin/groups/{group_id}")
        )
        return group_id

    def _create_user(self, key: str, *, send_invite: bool) -> tuple[str, str, str | None]:
        email = self.cfg.persona_email(key)
        response = self.admin.post(
            "/api/users", json={"email": email, "name": f"RC regression {key}", "send_invite": send_invite}
        )
        if response.status_code == 409:
            raise SeedError(f"user for persona {key} already exists; use a fresh AGNES_RC_RUN_ID")
        body = self._expect(response, 201, what=f"create user {key}")
        user_id = body["id"]
        self.register_cleanup(
            f"user {key} ({user_id})", self._delete_action(self.admin, f"/api/users/{user_id}?hard=true")
        )
        return email, user_id, body.get("invite_url")

    def _redeem_invite(self, key: str, email: str, invite_url: str | None, password: str) -> str:
        if not invite_url:
            raise SeedError(f"POST /api/users returned no invite_url for persona {key}")
        setup_token = (parse_qs(urlsplit(invite_url).query).get("token") or [""])[0]
        if not setup_token:
            raise SeedError(f"invite_url for persona {key} carries no setup token")
        response = self._anonymous.post(
            "/auth/password/setup", json={"email": email, "token": setup_token, "password": password}
        )
        body = self._expect(response, 200, what=f"password setup {key}")
        token = body.get("access_token")
        if not token:
            raise SeedError(f"password setup for persona {key} returned no access_token")
        return token

    def _mint_pat(self, persona: Persona) -> None:
        session = RemoteClient(self._base_url, persona.session_token, self.cfg.http_timeout_s)
        try:
            response = session.post(
                "/auth/tokens",
                json={"name": f"{self.cfg.prefix}{persona.key}", "expires_in_days": self.cfg.token_ttl_days},
            )
        finally:
            session.close()
        body = self._expect(response, 201, what=f"mint PAT {persona.key}")
        persona.pat = body.get("token")
        persona.pat_id = body.get("id")
        if not persona.pat or not persona.pat_id:
            raise SeedError(f"PAT mint for persona {persona.key} returned no token/id")
        self.register_cleanup(
            f"PAT of {persona.key} ({persona.pat_id})",
            self._delete_action(self.admin, f"/auth/admin/tokens/{persona.pat_id}"),
        )

    def _add_member(self, group_key: str, email: str) -> None:
        response = self.admin.post(f"/api/admin/groups/{self._groups[group_key]}/members", json={"email": email})
        self._expect(response, 201, what=f"add member to group {group_key}")

    def _seed_personas(self) -> dict[str, Persona]:
        self._groups[GROUP_A] = self._create_group(GROUP_A)
        self._groups[GROUP_B] = self._create_group(GROUP_B)
        personas: dict[str, Persona] = {}
        for key in INVITED_PERSONAS:
            email, user_id, invite_url = self._create_user(key, send_invite=True)
            password = secrets.token_urlsafe(24)
            persona = Persona(key=key, email=email, user_id=user_id, password=password)
            persona.session_token = self._redeem_invite(key, email, invite_url, password)
            self._mint_pat(persona)
            personas[key] = persona
        self._add_member(GROUP_A, personas["analyst_a"].email)
        self._add_member(GROUP_B, personas["analyst_b"].email)
        self._grant(GROUP_A, CHAT_RESOURCE, CHAT_RESOURCE)
        self.register_cleanup("persona chats", self._purge_chats_action())
        return personas

    def group_id(self, group_key: str) -> str:
        self.personas()
        return self._groups[group_key]

    def tables(self) -> SeededTables:
        if self._tables is None:
            self._tables = self._seed_tables()
        return self._tables

    def _create_collection(self, suffix: str) -> str:
        response = self.admin.post(
            "/api/collections",
            json={
                "name": f"{self.cfg.prefix}{suffix}",
                "slug": f"{self.cfg.slug_prefix}{suffix}",
                "description": "RC regression seed collection, safe to delete",
            },
        )
        body = self._expect(response, 201, what=f"create collection {suffix}")
        collection_id = body["id"]
        self._collections.append({"id": collection_id, "name": f"{self.cfg.prefix}{suffix}"})
        self.register_cleanup(
            f"collection {suffix} ({collection_id})",
            self._delete_action(self.admin, f"/api/collections/{collection_id}"),
        )
        if body.get("visibility") != "private":
            raise SeedError(
                f"collection {suffix} was created with visibility={body.get('visibility')!r}, not private; "
                "library.auto_share_admin_uploads must be off for the RBAC expectations to hold"
            )
        return collection_id

    def _upload(self, collection_id: str, files: dict[str, bytes]) -> dict[str, str]:
        multipart = [("files", (name, content, "text/csv")) for name, content in files.items()]
        response = self.admin.post(f"/api/collections/{collection_id}/files", files=multipart)
        self._expect(response, 201, what=f"upload into {collection_id}")
        deadline = time.monotonic() + self.cfg.upload_poll_s
        while True:
            listing = self.admin.get(f"/api/collections/{collection_id}/files", params={"limit": 50})
            rows = self._expect(listing, 200, what=f"list files of {collection_id}").get("files", [])
            by_name = {row.get("filename"): row for row in rows}
            statuses = {name: (by_name.get(name) or {}).get("processing_status") for name in files}
            if all(status in TERMINAL_FILE_STATUSES for status in statuses.values()):
                break
            if time.monotonic() > deadline:
                raise SeedError(f"ingest of {collection_id} not finished after {self.cfg.upload_poll_s}s: {statuses}")
            time.sleep(self.cfg.poll_interval_s)
        derived: dict[str, str] = {}
        for name in files:
            row = by_name[name]
            if row.get("processing_status") != "indexed":
                raise SeedError(f"ingest of {name} ended {row.get('processing_status')!r}, not indexed")
            detail = row.get("processing_detail") or {}
            if isinstance(detail, str):
                detail = json.loads(detail)
            table_id = detail.get("derived_table_id")
            if not table_id:
                raise SeedError(f"ingest of {name} produced no derived_table_id")
            derived[name] = table_id
        return derived

    def _create_package(self, suffix: str, table_ids: list[str]) -> str:
        response = self.admin.post(
            "/api/admin/data-packages",
            json={
                "name": f"{self.cfg.prefix}{suffix}",
                "slug": f"{self.cfg.slug_prefix}{suffix}",
                "description": "RC regression seed package, safe to delete",
                "status": "prod",
            },
        )
        package_id = self._expect(response, 201, what=f"create package {suffix}")["id"]
        self.register_cleanup(
            f"data package {suffix} ({package_id})",
            self._delete_action(self.admin, f"/api/admin/data-packages/{package_id}"),
        )
        for table_id in table_ids:
            added = self.admin.post(f"/api/admin/data-packages/{package_id}/tables", json={"table_id": table_id})
            self._expect(added, 200, 201, what=f"add table to package {suffix}")
        return package_id

    def _grant(self, group_key: str, resource_type: str, resource_id: str) -> None:
        body = {"group_id": self._groups[group_key], "resource_type": resource_type, "resource_id": resource_id}
        if resource_type == "data_package":
            body["requirement"] = "available"
        response = self.admin.post("/api/admin/grants", json=body)
        grant_id = self._expect(response, 201, what=f"grant {resource_type} to group {group_key}")["id"]
        self._grants.append({"id": grant_id, **body})
        self.register_cleanup(f"grant ({grant_id})", self._delete_action(self.admin, f"/api/admin/grants/{grant_id}"))

    def _wait_for_catalog(self, table_ids: list[str]) -> None:
        deadline = time.monotonic() + self.cfg.catalog_wait_s
        while time.monotonic() < deadline:
            response = self.admin.get(CATALOG_V2_PATH)
            listed = {
                str(t.get("id")) for t in (json_or_none(response) or {}).get("tables") or [] if isinstance(t, dict)
            }
            if response.status_code == 200 and all(table_id in listed for table_id in table_ids):
                return
            time.sleep(self.cfg.poll_interval_s)
        raise SeedError(f"catalog did not list {', '.join(table_ids)} within {self.cfg.catalog_wait_s}s")

    def _seed_tables(self) -> SeededTables:
        self.personas()
        granted_col = self._create_collection(GRANTED_COLLECTION)
        private_col = self._create_collection(PRIVATE_COLLECTION)
        ungranted_col = self._create_collection(UNGRANTED_COLLECTION)
        granted = self._upload(granted_col, {"sales.csv": sales_csv(), "customers.csv": customers_csv()})
        private = self._upload(private_col, {"payroll_secret.csv": payroll_csv()})
        ungranted = self._upload(ungranted_col, {"rcqa_ungranted.csv": ungranted_csv()})
        granted_pkg = self._create_package(GRANTED_COLLECTION, [granted["sales.csv"], granted["customers.csv"]])
        ungranted_pkg = self._create_package(UNGRANTED_COLLECTION, [ungranted["rcqa_ungranted.csv"]])
        self._grant(GROUP_A, "data_package", granted_pkg)
        self._wait_for_catalog([granted["sales.csv"], ungranted["rcqa_ungranted.csv"], private["payroll_secret.csv"]])
        return SeededTables(
            granted=granted["sales.csv"],
            customers=granted["customers.csv"],
            ungranted=ungranted["rcqa_ungranted.csv"],
            private_hr=private["payroll_secret.csv"],
            granted_package_id=granted_pkg,
            ungranted_package_id=ungranted_pkg,
        )

    def agent(self) -> SeededAgent | None:
        if self._agent is None and self._agent_unavailable is None:
            self._seed_agent()
        return self._agent

    @property
    def agent_unavailable_reason(self) -> str | None:
        self.agent()
        return self._agent_unavailable

    def _seed_agent(self) -> None:
        owner = self.client("analyst_a", "session")
        slug = f"{self.cfg.slug_prefix}agent"[:64].rstrip("-")
        response = owner.post(
            "/api/v1/agents",
            json={
                "name": f"{self.cfg.prefix}agent",
                "slug": slug,
                "description": "RC regression agent, safe to delete",
                "system_prompt": "You are a test agent. Follow the user's instruction literally. Never call tools.",
            },
        )
        if response.status_code in (403, 404, 501):
            self._agent_unavailable = f"agent profiles unavailable on the instance: {brief(response)}"
            return
        body = self._expect(response, 201, what="create agent")
        self._agent = SeededAgent(id=body["id"], slug=body.get("slug") or slug)
        self.register_cleanup(
            f"agent ({self._agent.id})", self._delete_action(owner, f"/api/v1/agents/{self._agent.id}")
        )

    def kept_resources(self) -> list[str]:
        return [label for label, _ in self._cleanups]

    def _persona_chat_ids(self, client: RemoteClient) -> list[str] | None:
        ids: list[str] = []
        cursor: str | None = None
        while True:
            params: dict[str, object] = {"all": "true", "limit": self.cfg.chat_purge_page_size}
            if cursor:
                params["cursor"] = cursor
            response = client.get(CHAT_SESSIONS, params=params)
            if response.status_code in CHAT_UNAVAILABLE_STATUSES:
                return None
            if response.status_code != 200:
                raise SeedError(brief(response))
            body = json_or_none(response)
            body = body if isinstance(body, dict) else {}
            ids.extend(str(s["id"]) for s in body.get("sessions") or [] if isinstance(s, dict) and s.get("id"))
            cursor = body.get("next_cursor")
            if not cursor:
                return ids

    def purge_persona_chats(self) -> list[str]:
        failures: list[str] = []
        for persona in (self._personas or {}).values():
            if not persona.pat:
                continue
            client = self.client(persona.key)
            try:
                chat_ids = self._persona_chat_ids(client)
            except SeedError as exc:
                failures.append(f"chats of {persona.key}: {exc}")
                continue
            for chat_id in chat_ids or []:
                response = client.delete(f"{CHAT_SESSIONS}/{chat_id}/permanent")
                if response.status_code not in CLEANUP_OK_STATUSES:
                    failures.append(f"chat {chat_id} of {persona.key}: {brief(response)}")
        return failures

    def _purge_chats_action(self) -> Callable[[], None]:
        def run() -> None:
            failures = self.purge_persona_chats()
            if failures:
                raise SeedError("; ".join(failures))

        return run

    def manifest(self) -> dict[str, object]:
        personas = self._personas or {}
        table_rows: list[dict[str, str]] = []
        package_rows: list[dict[str, str]] = []
        if self._tables is not None:
            table_rows = [{"label": label, "id": table_id} for label, table_id in self._tables.by_label().items()]
            table_rows.append({"label": "T4_customers", "id": self._tables.customers})
            package_rows = [
                {"id": self._tables.granted_package_id},
                {"id": self._tables.ungranted_package_id},
            ]
        return {
            "run_id": self.cfg.run_id,
            "prefix": self.cfg.prefix,
            "users": [{"key": p.key, "id": p.user_id, "email": p.email} for p in personas.values()],
            "groups": [
                {"key": key, "id": group_id, "name": f"{self.cfg.prefix}{key}"}
                for key, group_id in self._groups.items()
            ],
            "grants": list(self._grants),
            "collections": list(self._collections),
            "packages": package_rows,
            "tables": table_rows,
        }

    def teardown(self) -> list[str]:
        failures: list[str] = []
        while self._cleanups:
            label, action = self._cleanups.pop()
            try:
                action()
            except SeedError as exc:
                failures.append(f"{label}: {exc}")
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{label}: {type(exc).__name__}")
        self.close()
        return failures

    def close(self) -> None:
        for client in self._clients.values():
            client.close()
        self._clients.clear()
        self._anonymous.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Seed the standard tests/remote personas, groups, collections, tables and grants under "
            "AGNES_RC_RUN_ID and write what was created to --out. Without --keep the seed is removed again "
            "after the manifest is written."
        )
    )
    parser.add_argument("--out", required=True, help="path of the JSON manifest to write")
    parser.add_argument("--keep", action="store_true", help="leave the seeded objects on the instance")
    args = parser.parse_args(argv)
    cfg = load_config()
    if not cfg.configured or cfg.base_url is None:
        print(f"seed: {MISSING_ENV_REASON}", file=sys.stderr)
        return 2
    if args.keep and not RUN_PREFIX_RE.match(cfg.prefix):
        print(
            f"seed: --keep needs a purge-compatible {ENV_RUN_ID} (got prefix {cfg.prefix!r}); "
            "set it so _purge can remove the seed later",
            file=sys.stderr,
        )
        return 2
    with RemoteClient(cfg.base_url, cfg.admin_token, cfg.http_timeout_s, label="admin") as admin:
        seeder = Seeder(cfg, admin)
        keep = args.keep
        status = 1
        try:
            seeder.personas()
            seeder.tables()
            seeder.agent()
            with open(args.out, "w", encoding="utf-8") as handle:
                json.dump(seeder.manifest(), handle, indent=2, sort_keys=True)
            status = 0
        except SeedError as exc:
            print(f"seed: {exc}", file=sys.stderr)
        finally:
            if keep and status == 0:
                seeder.close()
            else:
                leftovers = seeder.teardown()
                for line in leftovers:
                    print(f"seed: NOT removed {line}", file=sys.stderr)
                if leftovers:
                    status = 1
        return status


if __name__ == "__main__":
    sys.exit(main())
