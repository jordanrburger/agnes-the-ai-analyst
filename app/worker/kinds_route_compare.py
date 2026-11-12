from __future__ import annotations

from typing import Any


def run_route_compare(payload: dict) -> dict[str, Any]:
    from connectors.llm.routing import routing_enabled
    from src import route_compare

    if not routing_enabled():
        raise RuntimeError("route-compare needs the llm_model_routing switch on")
    return route_compare.run(str(payload["purpose"]), str(payload["model"]), int(payload["sample"]))
