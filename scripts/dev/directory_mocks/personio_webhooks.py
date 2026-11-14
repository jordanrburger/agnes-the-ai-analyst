from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from scripts.dev.directory_mocks import common
from scripts.dev.directory_mocks.common import Response
from scripts.dev.directory_mocks.world import Person, iso, parse_time

SOURCES = (
    "https://developer.personio.de/reference/webhooks.md",
    "https://developer.personio.de/reference/post_v2-webhooks.md",
    "https://developer.personio.de/reference/post_v2-webhooks-id-signing-secret.md",
    "https://developer.personio.de/reference/post_v2-webhooks-id-redelivery.md",
)
COMPANY_ID = 7001
MAX_WEBHOOKS = 50
MAX_ATTEMPTS = 6
TIMEOUT_SECONDS = 3.0
GRACE_DAYS = 7
EVENTS = (
    "person.created",
    "person.updated",
    "person.deleted",
    "employment.created",
    "employment.updated",
    "employment.updated.cost-centers",
    "employment.deleted",
    "employment.started",
    "employment.terminated",
    "ping",
)
LOCAL_SUFFIXES = (".internal", ".local", ".lan", ".localdomain")

Sender = Callable[[str, dict[str, str], bytes], int]


def problem(status: int, title: str, detail: str) -> Response:
    from scripts.dev.directory_mocks.vendors.personio import problem as build

    return build(status, title, detail)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http_sender(url: str, headers: dict[str, str], body: bytes) -> int:
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0


def sign(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def is_private(host: str) -> bool:
    lowered = host.lower()
    if lowered == "localhost" or lowered.endswith(LOCAL_SUFFIXES):
        return True
    try:
        return ipaddress.ip_address(lowered.strip("[]")).is_private
    except ValueError:
        return False


class Webhooks:
    def __init__(self, mock: Any) -> None:
        self.mock = mock
        self.subscriptions: dict[str, dict[str, Any]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.sender: Sender | None = None
        self.sleep: Callable[[float], None] = time.sleep
        self.retry_delays: list[float] = [1.0, 2.0, 4.0, 8.0, 16.0]
        self.resign_retries = True
        self.background = False
        self.suppressed = False
        self.threads: list[threading.Thread] = []

    def _now(self) -> datetime:
        return self.mock.world._clock().astimezone(timezone.utc)

    def _timestamp(self, moment: datetime | None = None) -> str:
        return (moment or self._now()).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _log(self, entry: dict[str, Any]) -> None:
        self.mock.log.append({"event": "personio_webhook", **entry})

    def _secrets_of(self, subscription: dict[str, Any]) -> list[dict[str, str]]:
        now = self._now()
        live = [subscription["active"]]
        for previous in subscription["previous"]:
            if previous["expires"] > now:
                live.append(previous)
        return live

    def _new_secret(self) -> dict[str, Any]:
        return {"id": str(uuid.uuid4()), "value": secrets.token_hex(32)}

    def _public(self, subscription: dict[str, Any], with_secret: bool) -> dict[str, Any]:
        out = {
            "id": subscription["id"],
            "url": subscription["url"],
            "description": subscription["description"],
            "status": subscription["status"],
            "auth_type": subscription["auth_type"],
            "enabled_events": list(subscription["enabled_events"]),
            "signing": {"active_secret": {"id": subscription["active"]["id"]}},
        }
        if with_secret:
            out["signing"]["active_secret"]["value"] = subscription["active"]["value"]
        return out

    def handle(self, method: str, parts: list[str], query: dict[str, str], body: bytes) -> Response:
        if not parts:
            if method == "POST":
                return self._create(body)
            if method == "GET":
                rows = [self._public(s, False) for s in self.subscriptions.values()]
                return common.json_response(200, {"_data": rows, "_meta": {"links": {}}})
            return problem(405, "Method Not Allowed", "Use GET or POST.")
        subscription = self.subscriptions.get(parts[0])
        if subscription is None:
            return problem(404, "Not Found", "Webhook not found")
        action = parts[1] if len(parts) > 1 else None
        if action is None:
            if method == "PATCH":
                return self._patch(subscription, body)
            if method == "DELETE":
                del self.subscriptions[subscription["id"]]
                return 204, {}, b""
            if method == "GET":
                return common.json_response(200, {"_data": self._public(subscription, False)})
        if action == "signing-secret" and method == "POST":
            subscription["previous"].append(
                {**subscription["active"], "expires": self._now() + timedelta(days=GRACE_DAYS)}
            )
            subscription["active"] = self._new_secret()
            return common.json_response(200, {"_data": self._public(subscription, True)})
        if action == "ping" and method == "POST":
            return self._ping(subscription)
        if action == "redelivery" and method == "POST":
            return self._redeliver(subscription, body)
        if action == "events" and method == "GET":
            return common.json_response(
                200, {"_data": list(self.events.get(subscription["id"], [])), "_meta": {"links": {}}}
            )
        return problem(404, "Not Found", "No such webhook operation")

    def _create(self, body: bytes) -> Response:
        try:
            data = json.loads(body.decode() or "{}")
        except ValueError:
            return problem(400, "Bad Request", "The body is not valid JSON.")
        url = str(data.get("url") or "")
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            return problem(422, "Unprocessable Entity", "URL does not use HTTPS scheme")
        if self.mock.flags["personio"].get("private_urls") or is_private(parts.hostname):
            return problem(422, "Unprocessable Entity", f"URL host {parts.hostname} resolves to a private address")
        if any(s["url"] == url for s in self.subscriptions.values()):
            return problem(409, "Conflict", "A webhook with this URL already exists")
        if len(self.subscriptions) >= MAX_WEBHOOKS:
            return problem(422, "Unprocessable Entity", f"A company can have at most {MAX_WEBHOOKS} webhooks")
        events = data.get("enabled_events") or []
        unknown = [e for e in events if e not in EVENTS]
        if unknown:
            return problem(422, "Unprocessable Entity", f"Unknown events: {', '.join(unknown)}")
        subscription = {
            "id": str(uuid.uuid4()),
            "url": url,
            "description": str(data.get("description") or ""),
            "status": data.get("status") or "DISABLED",
            "auth_type": data.get("auth_type") or "TOKEN",
            "token": data.get("token"),
            "enabled_events": list(events),
            "active": self._new_secret(),
            "previous": [],
        }
        self.subscriptions[subscription["id"]] = subscription
        self.events[subscription["id"]] = []
        return common.json_response(201, {"_data": self._public(subscription, True)})

    def _patch(self, subscription: dict[str, Any], body: bytes) -> Response:
        try:
            data = json.loads(body.decode() or "{}")
        except ValueError:
            return problem(400, "Bad Request", "The body is not valid JSON.")
        for name in ("status", "description", "enabled_events", "auth_type"):
            if name in data:
                subscription[name] = data[name]
        return common.json_response(200, {"_data": self._public(subscription, False)})

    def envelope(
        self,
        event_name: str,
        payload: dict[str, Any],
        subscription: dict[str, Any],
        occurred_at: datetime | None = None,
    ) -> bytes:
        body = {
            "company_id": COMPANY_ID,
            "occurred_at": iso(occurred_at or self._now()),
            "event_name": event_name,
            "payload": payload,
            "meta": {"webhook_id": subscription["id"]},
        }
        return json.dumps(body, separators=(",", ":")).encode()

    def headers_for(
        self, subscription: dict[str, Any], body: bytes, *, secret: str | None = None, timestamp: str | None = None
    ) -> dict[str, str]:
        stamp = timestamp or self._timestamp()
        if secret is not None:
            values, ids = [sign(secret, stamp, body)], ["unknown"]
        else:
            live = self._secrets_of(subscription)
            values, ids = [sign(s["value"], stamp, body) for s in live], [s["id"] for s in live]
        out = {
            "Content-Type": "application/json",
            "X-Personio-Webhook-Timestamp": stamp,
            "X-Personio-Webhook-Signature": ",".join(values),
            "X-Personio-Webhook-Signature-Key-Ids": ",".join(ids),
        }
        if subscription.get("auth_type") == "TOKEN" and subscription.get("token"):
            out["Authorization"] = subscription["token"]
        return out

    def deliver(
        self,
        subscription: dict[str, Any],
        body: bytes,
        *,
        secret: str | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        attempts = 0
        status = 0
        delays = list(self.retry_delays)
        while attempts < MAX_ATTEMPTS:
            attempts += 1
            headers = self.headers_for(
                subscription,
                body,
                secret=secret,
                timestamp=timestamp if (attempts == 1 or not self.resign_retries) else None,
            )
            status = self.sender(subscription["url"], headers, body) if self.sender else 0
            self._log(
                {
                    "webhook": subscription["id"],
                    "attempt": attempts,
                    "status": status,
                    "timestamp": headers["X-Personio-Webhook-Timestamp"],
                }
            )
            retry = status == 0 or (500 <= status < 600 and status != 501)
            if not retry or attempts >= MAX_ATTEMPTS:
                break
            self.sleep(delays.pop(0) if delays else 0.0)
        record = {
            "event_name": json.loads(body)["event_name"],
            "occurred_at": json.loads(body)["occurred_at"],
            "status_code": status,
            "attempts": attempts,
            "is_delivered": 200 <= status < 300,
        }
        self.events.setdefault(subscription["id"], []).append({**record, "body": body.decode()})
        return record

    def _run(self, work: Callable[[], Any]) -> Any:
        if self.background:
            thread = threading.Thread(target=work, daemon=True)
            thread.start()
            self.threads.append(thread)
            return None
        return work()

    def _ping(self, subscription: dict[str, Any]) -> Response:
        body = self.envelope("ping", {}, subscription)
        record = self.deliver(subscription, body)
        return common.json_response(
            200,
            {
                "_data": {
                    "is_delivered": record["is_delivered"],
                    "status_code": record["status_code"],
                    "attempts": record["attempts"],
                }
            },
        )

    def _redeliver(self, subscription: dict[str, Any], body: bytes) -> Response:
        try:
            data = json.loads(body.decode() or "{}")
        except ValueError:
            return problem(400, "Bad Request", "The body is not valid JSON.")
        lower = parse_time(data["occurred_at.gte"]) if data.get("occurred_at.gte") else None
        upper = parse_time(data["occurred_at.lte"]) if data.get("occurred_at.lte") else None
        chosen = [
            e
            for e in self.events.get(subscription["id"], [])
            if e["event_name"] != "ping"
            and (lower is None or parse_time(e["occurred_at"]) >= lower)
            and (upper is None or parse_time(e["occurred_at"]) <= upper)
        ][:100]
        payloads = [e["body"].encode() for e in chosen]

        def work() -> None:
            for raw in payloads:
                self.deliver(subscription, raw)

        self._run(work)
        return common.json_response(202, {"_data": {"redelivery_id": str(uuid.uuid4()), "total": len(payloads)}})

    def targets(self, event_name: str) -> list[dict[str, Any]]:
        return [
            s for s in self.subscriptions.values() if s["status"] == "ENABLED" and event_name in s["enabled_events"]
        ]

    def emit(
        self,
        event_name: str,
        person: Person | None,
        *,
        secret: str | None = None,
        timestamp: str | None = None,
        repeat: int = 1,
        twice_with_new_timestamp: bool = False,
    ) -> int:
        sent = 0
        for subscription in self.targets(event_name):
            if person is None:
                payload: dict[str, Any] = {}
            elif event_name.startswith("employment."):
                payload = {"employment": {"id": person.employment_id, "person_id": person.personio_id}}
            else:
                payload = {"person": {"id": person.personio_id}}
            body = self.envelope(event_name, payload, subscription)

            def work(subscription=subscription, body=body) -> None:
                for _ in range(repeat):
                    self.deliver(subscription, body, secret=secret, timestamp=timestamp)
                if twice_with_new_timestamp:
                    self.deliver(subscription, body, secret=secret)

            self._run(work)
            sent += repeat + int(twice_with_new_timestamp)
        return sent

    def on_change(self, person: Person, kind: str) -> None:
        if self.suppressed or not self.subscriptions:
            return
        names = {
            "update": ("person.updated",),
            "hr": ("employment.updated",),
            "soft": ("person.updated", "employment.updated"),
            "hard": ("person.deleted",),
            "create": ("person.created", "employment.created"),
        }.get(kind, ("person.updated",))
        for name in names:
            self.emit(name, person)
