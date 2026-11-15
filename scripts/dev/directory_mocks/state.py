from __future__ import annotations

import hmac
import json
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from scripts.dev.directory_mocks import scenarios
from scripts.dev.directory_mocks.personio_webhooks import Webhooks
from scripts.dev.directory_mocks.common import VENDORS, Response, json_response
from scripts.dev.directory_mocks.world import World, iso


def _vendor_module(vendor: str):
    from scripts.dev.directory_mocks.vendors import entra, google, okta, personio, workday

    return {"entra": entra, "okta": okta, "google": google, "workday": workday, "personio": personio}[vendor]


class Mock:
    def __init__(self, control_secret: str | None = None, clock: Callable[[], datetime] | None = None) -> None:
        self.control_secret = control_secret
        self._clock = clock
        self._lock = threading.RLock()
        self.log: list[dict[str, Any]] = []
        self.world = World(clock)
        self.flags: dict[str, dict[str, Any]] = {vendor: {} for vendor in VENDORS}
        self.tokens: dict[str, set[str]] = {vendor: set() for vendor in VENDORS}
        self.served: dict[str, Any] = {}
        self.webhooks = Webhooks(self)
        self.world.listeners.append(self.webhooks.on_change)
        self.scim_sender: Any = None

    def reset(self) -> None:
        with self._lock:
            previous = self.webhooks
            self.world = World(self._clock)
            self.webhooks = Webhooks(self)
            self.webhooks.sender = previous.sender
            self.webhooks.sleep = previous.sleep
            self.webhooks.retry_delays = previous.retry_delays
            self.webhooks.resign_retries = previous.resign_retries
            self.webhooks.background = previous.background
            self.world.listeners.append(self.webhooks.on_change)
            self.flags = {vendor: {} for vendor in VENDORS}
            self.tokens = {vendor: set() for vendor in VENDORS}
            self.served = {}
            self.log.append({"event": "reset", "at": iso(datetime.now(timezone.utc))})

    def handle(
        self, vendor: str, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes
    ) -> Response:
        if vendor not in VENDORS:
            return json_response(404, {"error": "unknown_vendor"})
        lowered = {key.lower(): value for key, value in headers.items()}
        with self._lock:
            status, out_headers, out_body = _vendor_module(vendor).handle(
                self, method.upper(), path, query, lowered, body
            )
            self.log.append(
                {
                    "n": len(self.log) + 1,
                    "vendor": vendor,
                    "method": method.upper(),
                    "path": path,
                    "query": dict(query),
                    "status": status,
                    "at": iso(datetime.now(timezone.utc)),
                }
            )
        return status, out_headers, out_body

    def scenario(self, name: str, vendor: str | None = None, params: dict | None = None) -> dict:
        with self._lock:
            result = scenarios.apply(self, name, vendor, params or {})
            self.log.append(
                {"event": "scenario", "name": name, "vendor": vendor, "params": params or {}, "result": result}
            )
            return result

    def authorised(self, headers: dict[str, str]) -> bool:
        if self.control_secret is None:
            return False
        supplied = headers.get("x-control-secret", "")
        return hmac.compare_digest(supplied.encode(), self.control_secret.encode())

    def control(self, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes) -> Response:
        lowered = {key.lower(): value for key, value in headers.items()}
        if not self.authorised(lowered):
            return json_response(401, {"error": "control_secret_required"})
        if method == "POST" and path == "/_control/reset":
            self.reset()
            return json_response(200, {"ok": True})
        if method == "GET" and path == "/_control/log":
            with self._lock:
                return json_response(200, {"entries": list(self.log)})
        prefix = "/_control/scenario/"
        if method == "POST" and path.startswith(prefix):
            name = path[len(prefix) :]
            try:
                params = json.loads(body.decode() or "{}")
            except ValueError:
                return json_response(400, {"error": "invalid_json"})
            if not isinstance(params, dict):
                return json_response(400, {"error": "invalid_json"})
            vendor = params.pop("vendor", None) or query.get("vendor")
            if vendor is not None and vendor not in VENDORS:
                return json_response(400, {"error": "unknown_vendor", "vendors": list(VENDORS)})
            if name not in scenarios.NAMES:
                return json_response(404, {"error": "unknown_scenario", "scenarios": list(scenarios.NAMES)})
            try:
                return json_response(200, self.scenario(name, vendor, params))
            except (ValueError, KeyError) as exc:
                return json_response(400, {"error": "bad_scenario_params", "detail": str(exc)})
        return json_response(404, {"error": "not_found"})
