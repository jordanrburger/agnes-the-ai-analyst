from fastapi.dependencies.utils import get_flat_dependant
from fastapi.routing import APIRoute

from app.cursor import MAX_OFFSET

POSITION_PARAMS = {"offset", "skip", "page"}


def _upper_bound(field_info) -> int | None:
    bounds = [getattr(m, "le", None) for m in field_info.metadata] + [
        getattr(m, "lt", None) for m in field_info.metadata
    ]
    bounds = [b for b in bounds if b is not None]
    return min(bounds) if bounds else None


def test_every_position_query_param_is_bounded(shared_app):
    unbounded = []
    for route in shared_app.routes:
        if not isinstance(route, APIRoute):
            continue
        for param in get_flat_dependant(route.dependant).query_params:
            if param.alias not in POSITION_PARAMS or param.field_info.annotation is str:
                continue
            bound = _upper_bound(param.field_info)
            if bound is None or bound > MAX_OFFSET:
                unbounded.append(f"{route.path}?{param.alias}")
    assert not unbounded, f"declare le=MAX_OFFSET (app/cursor.py) on: {sorted(set(unbounded))}"
