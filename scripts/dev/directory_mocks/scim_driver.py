from __future__ import annotations

from collections.abc import Callable
from typing import Any

from scripts.dev.directory_mocks.world import Person, World

SOURCES = (
    "https://learn.microsoft.com/en-us/entra/identity/app-provisioning/use-scim-to-provision-users-and-groups",
    "https://developer.okta.com/docs/api/openapi/okta-scim/guides/scim-20",
    "https://datatracker.ietf.org/doc/html/rfc7644",
)
CORE = "urn:ietf:params:scim:schemas:core:2.0:User"
ENTERPRISE = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
PATCH_OP = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
FLAVOURS = ("entra", "okta")

Transport = Callable[[str, str, dict[str, Any] | None, dict[str, str] | None], tuple[int, dict[str, Any]]]


def httpx_transport(base_url: str, token: str, client: Any = None) -> Transport:
    import httpx

    http = client or httpx.Client(timeout=15.0, follow_redirects=False)

    def send(method: str, path: str, body: dict | None, params: dict | None) -> tuple[int, dict]:
        response = http.request(
            method,
            base_url.rstrip("/") + path,
            json=body,
            params=params,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/scim+json"},
        )
        try:
            data = response.json() if response.content else {}
        except ValueError:
            data = {}
        return response.status_code, data

    return send


class ScimDriver:
    def __init__(self, flavour: str, send: Transport, world: World) -> None:
        if flavour not in FLAVOURS:
            raise ValueError(f"flavour must be one of {FLAVOURS}")
        self.flavour = flavour
        self.send = send
        self.world = world
        self.ids: dict[str, str] = {}
        self.calls: list[dict[str, Any]] = []

    def _op(self, name: str) -> str:
        return name.capitalize() if self.flavour == "entra" else name.lower()

    def _call(self, method: str, path: str, body: dict | None = None, params: dict | None = None) -> tuple[int, dict]:
        status, data = self.send(method, path, body, params)
        self.calls.append({"method": method, "path": path, "status": status})
        return status, data

    def user_body(self, person: Person) -> dict[str, Any]:
        manager = self.world.manager_of(person)
        enterprise: dict[str, Any] = {
            "employeeNumber": person.employee_id,
            "department": self.world.unit_of(person).name,
        }
        manager_id = self.ids.get(manager.key) if manager else None
        if manager_id:
            if self.flavour == "entra":
                enterprise["manager"] = {"value": manager_id}
            else:
                enterprise["manager"] = manager_id
        return {
            "schemas": [CORE, ENTERPRISE],
            "externalId": person.employee_id,
            "userName": person.email,
            "active": True,
            "displayName": person.name,
            "name": {"givenName": person.first, "familyName": person.last},
            "title": person.title,
            "emails": [{"value": person.email, "type": "work", "primary": True}],
            ENTERPRISE: enterprise,
        }

    def lookup(self, user_name: str) -> list[dict[str, Any]]:
        if self.flavour == "entra":
            params = {"filter": f'userName eq "{user_name}"'}
        else:
            params = {"filter": f'userName eq "{user_name}"', "startIndex": "1", "count": "100"}
        status, data = self._call("GET", "/Users", None, params)
        if status == 404:
            return []
        return list(data.get("Resources") or [])

    def create(self, person: Person) -> tuple[int, dict[str, Any]]:
        if self.lookup(person.email):
            raise ValueError(f"{person.email} already provisioned")
        status, data = self._call("POST", "/Users", self.user_body(person))
        if status == 201:
            self.ids[person.key] = data["id"]
        return status, data

    def people(self, count: int) -> list[Person]:
        return list(self.world.people.values())[:count]

    def create_all(self, count: int) -> list[str]:
        created = []
        for person in self.people(count):
            status, _ = self.create(person)
            if status == 201:
                created.append(person.key)
        return created

    def deactivate(self, person: Person) -> int:
        scim_id = self.ids[person.key]
        if self.flavour == "entra":
            body = {
                "schemas": [PATCH_OP],
                "Operations": [{"op": self._op("replace"), "path": "active", "value": "False"}],
            }
            return self._call("PATCH", f"/Users/{scim_id}", body)[0]
        body = self.user_body(person)
        body["active"] = False
        return self._call("PUT", f"/Users/{scim_id}", body)[0]

    def patch_title(self, person: Person, title: str) -> int:
        body = {
            "schemas": [PATCH_OP],
            "Operations": [{"op": self._op("replace"), "path": "title", "value": title}],
        }
        return self._call("PATCH", f"/Users/{self.ids[person.key]}", body)[0]

    def put(self, person: Person) -> int:
        return self._call("PUT", f"/Users/{self.ids[person.key]}", self.user_body(person))[0]

    def delete(self, person: Person) -> int:
        return self._call("DELETE", f"/Users/{self.ids[person.key]}")[0]

    def run(self, count: int = 10) -> dict[str, Any]:
        created = self.create_all(count)
        found = sum(1 for person in self.people(count) if self.lookup(person.email))
        people = self.people(count)
        last = people[-1]
        outcome: dict[str, Any] = {"created": len(created), "found": found, "deactivated": last.key}
        self.deactivate(last)
        if self.flavour == "entra":
            gone = people[-2]
            self.delete(gone)
            outcome["deleted"] = gone.key
        outcome["calls"] = len(self.calls)
        return outcome
