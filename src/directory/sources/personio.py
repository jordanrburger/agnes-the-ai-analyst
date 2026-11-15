from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx

from src.directory.sources.hr import HrError, HrListing, HrRow, HrSettings
from src.directory.sources import hr as _hr

DEFAULT_BASE_URL = "https://api.personio.de"
PERSONS_LIMIT = 50
ORG_UNITS_LIMIT = 100
MAX_PAGES = 5000
FULL_EVERY = timedelta(hours=24)
UNIT_TTL_SECONDS = 600.0
TOKEN_CACHE_MAX_SECONDS = 3600
WEBHOOK_EVENTS = (
    "person.created",
    "person.updated",
    "person.deleted",
    "employment.created",
    "employment.updated",
    "employment.deleted",
    "employment.started",
    "employment.terminated",
)
SCOPES = {
    403: "personio:persons:read",
}


def _date(value: object) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def problem_detail(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return (response.text or "")[:300] or None
    if not isinstance(body, dict):
        return None
    errors = body.get("errors")
    first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
    text = ": ".join(str(part) for part in (first.get("title"), first.get("detail")) if part)
    trace = body.get("personio_trace_id")
    if trace:
        text = f"{text} (trace {trace})" if text else f"trace {trace}"
    return text[:500] or None


class PersonioClient:
    def __init__(self, settings: HrSettings, client_secret: str, *, http: httpx.Client | None = None) -> None:
        if not settings.client_id:
            raise HrError("not_configured", "Personio needs client_id.")
        self.settings = settings
        self._secret = client_secret
        self._http = http
        self._owns = False
        self._token: str | None = None
        self._lock = threading.Lock()
        self.requests = 0

    @property
    def base(self) -> str:
        return self.settings.base_url or DEFAULT_BASE_URL

    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http, self._owns = _hr.http_client()
        return self._http

    def close(self) -> None:
        if self._owns and self._http is not None:
            self._http.close()
            self._http = None

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        self.requests += 1
        try:
            return self._client().request(method, url, **kwargs)
        except Exception as exc:
            raise HrError("network", "The Personio host could not be reached.") from exc

    @property
    def _cache_key(self) -> str:
        digest = hashlib.sha256(f"{self.base}|{self.settings.client_id}|{self._secret}".encode()).hexdigest()[:32]
        return f"directory-personio-token:{digest}"

    def _cached_token(self) -> str | None:
        try:
            from app.coordination import coordination

            return coordination().kv_get(self._cache_key)
        except Exception:
            return None

    def _remember_token(self, token: str, expires_in: object) -> None:
        lifetime = int(expires_in) if isinstance(expires_in, (int, float)) and expires_in > 0 else 3600
        try:
            from app.coordination import coordination

            coordination().kv_set(self._cache_key, token, ttl_s=max(min(lifetime - 120, TOKEN_CACHE_MAX_SECONDS), 30))
        except Exception:
            pass

    def _forget_token(self) -> None:
        self._token = None
        try:
            from app.coordination import coordination

            coordination().kv_delete(self._cache_key)
        except Exception:
            pass

    def _authorise(self) -> str:
        with self._lock:
            if self._token:
                return self._token
            cached = self._cached_token()
            if cached:
                self._token = cached
                return cached
            response = self._send(
                "POST",
                f"{self.base}/v2/auth/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.settings.client_id,
                    "client_secret": self._secret,
                },
            )
            if response.status_code >= 400:
                detail = problem_detail(response)
                if response.status_code == 429:
                    raise HrError("rate_limited", detail)
                raise HrError("credentials_rejected", detail or "Personio rejected the client credentials.")
            issued = response.json()
            token = issued.get("access_token")
            if not token:
                raise HrError("bad_response", "Personio returned no access token.")
            self._token = token
            self._remember_token(token, issued.get("expires_in"))
            return token

    def request(
        self, method: str, path: str, *, params: dict | None = None, body: dict | None = None, _retried: bool = False
    ) -> httpx.Response:
        url = path if path.startswith("https://") else f"{self.base}{path}"
        if not url.startswith(f"{self.base.rstrip('/')}/"):
            raise HrError("bad_response", "Personio pointed to another host; the request was not sent.")
        response = self._send(
            method,
            url,
            params=params,
            json=body,
            headers={"Authorization": f"Bearer {self._authorise()}", "Accept": "application/json"},
        )
        status = response.status_code
        if status < 400:
            return response
        detail = problem_detail(response)
        if status == 401:
            self._forget_token()
            if not _retried:
                return self.request(method, path, params=params, body=body, _retried=True)
            raise HrError("unauthorized", detail)
        if status == 403:
            raise HrError("permission_missing", detail, missing_scope=SCOPES[403])
        if status == 404:
            raise HrError("not_found", detail)
        if status == 412:
            raise HrError("precondition_failed", detail)
        if status == 409:
            raise HrError("conflict", detail)
        if status == 429:
            raise HrError("rate_limited", detail)
        if status >= 500:
            raise HrError("server_error", detail)
        raise HrError("request_rejected", detail)

    def pages(self, path: str, params: dict) -> list[dict]:
        rows: list[dict] = []
        url: str = path
        query: dict | None = params
        for _ in range(MAX_PAGES):
            body = self.request("GET", url, params=query).json()
            rows.extend(body.get("_data") or [])
            href = ((body.get("_meta") or {}).get("links") or {}).get("next", {}).get("href")
            if not href:
                return rows
            url, query = href, None
        raise HrError("bad_response", "Personio paging did not end.")


_unit_cache: dict[str, tuple[float, dict[str, dict]]] = {}


def clear_unit_cache() -> None:
    _unit_cache.clear()


def load_units(client: PersonioClient, call: Callable, *, fresh: bool = False) -> dict[str, dict] | None:
    key = f"{client.base}|{client.settings.client_id}"
    cached = _unit_cache.get(key)
    if cached and not fresh and time.monotonic() - cached[0] < UNIT_TTL_SECONDS:
        return cached[1]
    try:
        rows = call(
            lambda: client.pages(
                "/v2/org-units", {"type": "department", "include_parent_chain": "true", "limit": ORG_UNITS_LIMIT}
            )
        )
    except HrError as error:
        if error.code == "precondition_failed":
            return None
        raise
    units = {str(r["id"]): r for r in rows if r.get("id") is not None}
    _unit_cache[key] = (time.monotonic(), units)
    return units


def unit_path(units: dict[str, dict] | None, org_units: list[dict]) -> tuple[str, ...] | None:
    departments = [u for u in org_units if isinstance(u, dict) and u.get("type") == "department"]
    if not departments:
        return None
    entry = departments[0]
    known = (units or {}).get(str(entry.get("id")))
    if known is not None:
        chain = [c.get("name") for c in known.get("parent_chain") or [] if c.get("name")]
        return tuple([*chain, str(known.get("name"))]) if known.get("name") else None
    return (str(entry["name"]),) if entry.get("name") else None


def _pick(employments: list[dict]) -> dict | None:
    if not employments:
        return None
    live = [e for e in employments if e.get("status") in ("ACTIVE", "LEAVE", "ONBOARDING")]
    return (live or employments)[0]


def build_row(
    person: dict, employments: list[dict], units: dict[str, dict] | None, today: date, show_future: bool
) -> HrRow:
    employment = _pick(employments) or {}
    supervisor = (employment.get("supervisor") or {}).get("id")
    start = _date(employment.get("start_date"))
    end = _date(employment.get("termination_date")) or _date(employment.get("last_working_day"))
    raw = employment.get("status") or ("INACTIVE" if person.get("status") == "INACTIVE" else "ACTIVE")
    if person.get("status") == "INACTIVE" or raw == "INACTIVE" or (end is not None and end <= today):
        status = "terminated"
    elif raw == "ONBOARDING" or (start is not None and start > today):
        status = "active" if show_future else "future"
    elif raw == "LEAVE":
        status = "leave"
    else:
        status = "active"
    name = " ".join(p for p in (person.get("first_name"), person.get("last_name")) if p) or None
    external = {"person_id": str(person["id"])}
    if employment.get("id"):
        external["employment_id"] = str(employment["id"])
    return HrRow(
        key=str(person["id"]),
        email=person.get("email"),
        name=name,
        title=(employment.get("position") or {}).get("title"),
        unit_path=unit_path(units, employment.get("org_units") or []),
        manager_ids={"ref": str(supervisor)} if supervisor else {},
        status=status,
        start_date=start,
        end_date=end,
        external_ids=external,
    )


def read_employments(client: PersonioClient, call: Callable, person_id: str) -> list[dict]:
    return call(lambda: client.pages(f"/v2/persons/{person_id}/employments", {"limit": PERSONS_LIMIT}))


def read_person(
    settings: HrSettings, secret: str, person_id: str, *, deadline: float, sleep=time.sleep, http=None
) -> HrRow | None:
    from app.auth.directory_sync import retry

    client = PersonioClient(settings, secret, http=http)

    def call(fn):
        return retry.call(fn, deadline=deadline, sleep=sleep)

    try:
        try:
            person = call(lambda: client.request("GET", f"/v2/persons/{person_id}").json()["_data"])
        except HrError as error:
            if error.code == "not_found":
                return None
            raise
        employments = read_employments(client, call, person_id)
        units = load_units(client, call)
        if employments and units is not None:
            wanted = {str(u.get("id")) for e in employments for u in e.get("org_units") or []}
            if wanted - set(units):
                units = load_units(client, call, fresh=True)
        return build_row(person, employments, units, datetime.now(UTC).date(), settings.show_future_hires)
    finally:
        client.close()


def list_people(
    settings: HrSettings,
    secret: str,
    cursor: str | None,
    *,
    force_full: bool,
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
    http: httpx.Client | None = None,
    limit: int | None = None,
    known: Iterable[str] = (),
) -> HrListing:
    from app.auth.directory_sync import retry

    now = datetime.now(UTC)
    today = now.date()
    state: dict = {}
    if cursor:
        try:
            loaded = json.loads(cursor)
            state = loaded if isinstance(loaded, dict) else {}
        except ValueError:
            state = {}
    through = datetime.fromisoformat(state["through"]) if state.get("through") else None
    full_at = datetime.fromisoformat(state["full_at"]) if state.get("full_at") else None
    full = force_full or through is None or full_at is None or now - full_at >= FULL_EVERY
    client = PersonioClient(settings, secret, http=http)

    def call(fn):
        return retry.call(fn, deadline=deadline, sleep=sleep)

    try:
        params: dict[str, Any] = {"limit": PERSONS_LIMIT}
        if limit is not None:
            params["limit"] = min(limit, PERSONS_LIMIT)
        elif not full and through is not None:
            params["updated_at.gt"] = through.strftime("%Y-%m-%dT%H:%M:%SZ")
        people = call(lambda: client.pages("/v2/persons", params))
        if limit is not None:
            people = people[:limit]
        units = load_units(client, call, fresh=full)
        if not full and limit is None and through is not None:
            seen = {str(p["id"]) for p in people}
            stamp = through.strftime("%Y-%m-%dT%H:%M:%SZ")
            for key in sorted(set(known) - seen):
                retry.check_deadline(deadline, HrError("timeout", "The read used up its time."))
                if client.requests > settings.request_budget:
                    break
                changed = call(
                    lambda key=key: client.pages(f"/v2/persons/{key}/employments", {"limit": 1, "updated_at.gt": stamp})
                )
                if changed:
                    try:
                        people.append(call(lambda key=key: client.request("GET", f"/v2/persons/{key}").json()["_data"]))
                    except HrError as error:
                        if error.code != "not_found":
                            raise
        rows = []
        for person in people:
            retry.check_deadline(deadline, HrError("timeout", "The read used up its time."))
            if client.requests > settings.request_budget:
                raise HrError(
                    "budget_exceeded",
                    "The request budget of this source is used up for this run; the next run starts again from the first page.",
                )
            employments = read_employments(client, call, str(person["id"]))
            rows.append(build_row(person, employments, units, today, settings.show_future_hires))
        cursor_out = None
        if limit is None:
            cursor_out = json.dumps(
                {"through": now.isoformat(), "full_at": (now if full else full_at or now).isoformat()}
            )
        return HrListing(
            rows=rows,
            full=full and limit is None,
            cursor=cursor_out,
            complete=full and limit is None,
            requests=client.requests,
        )
    finally:
        client.close()


def register_webhook(settings: HrSettings, secret: str, url: str, *, http=None) -> dict:
    client = PersonioClient(settings, secret, http=http)
    try:
        body = {
            "url": url,
            "description": "Agnes directory",
            "enabled_events": list(WEBHOOK_EVENTS),
            "status": "ENABLED",
            "auth_type": "NONE",
        }
        try:
            created = client.request("POST", "/v2/webhooks", body=body).json()["_data"]
            return {"id": str(created["id"]), "signing": created.get("signing"), "adopted": False}
        except HrError as error:
            if error.code != "conflict":
                raise
        existing = next((w for w in client.pages("/v2/webhooks", {}) if w.get("url") == url and w.get("id")), None)
        if existing is None:
            raise HrError("conflict", "Personio reports a webhook with this address but does not list it.")
        webhook_id = str(existing["id"])
        client.request(
            "PATCH", f"/v2/webhooks/{webhook_id}", body={"enabled_events": list(WEBHOOK_EVENTS), "status": "ENABLED"}
        )
        rotated = client.request("POST", f"/v2/webhooks/{webhook_id}/signing-secret").json().get("_data") or {}
        return {"id": webhook_id, "signing": rotated.get("signing"), "adopted": True}
    finally:
        client.close()


def rotate_webhook_secret(settings: HrSettings, secret: str, webhook_id: str, *, http=None) -> str:
    client = PersonioClient(settings, secret, http=http)
    try:
        data = client.request("POST", f"/v2/webhooks/{webhook_id}/signing-secret").json()["_data"]
        value = ((data.get("signing") or {}).get("active_secret") or {}).get("value")
        if not value:
            raise HrError("bad_response", "Personio returned no signing secret.")
        return value
    finally:
        client.close()


def redeliver_webhook(settings: HrSettings, secret: str, webhook_id: str, since: datetime, *, http=None) -> dict:
    client = PersonioClient(settings, secret, http=http)
    try:
        body = {"occurred_at.gte": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
        return client.request("POST", f"/v2/webhooks/{webhook_id}/redelivery", body=body).json().get("_data") or {}
    finally:
        client.close()


def delete_webhook(settings: HrSettings, secret: str, webhook_id: str, *, http=None) -> None:
    client = PersonioClient(settings, secret, http=http)
    try:
        client.request("DELETE", f"/v2/webhooks/{webhook_id}")
    finally:
        client.close()


def ping_webhook(settings: HrSettings, secret: str, webhook_id: str, *, http=None) -> dict:
    client = PersonioClient(settings, secret, http=http)
    try:
        return client.request("POST", f"/v2/webhooks/{webhook_id}/ping").json().get("_data") or {}
    finally:
        client.close()
