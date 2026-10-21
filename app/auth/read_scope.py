from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Request

from app.auth.access import require_collection_access
from app.auth.dependencies import get_current_user
from src.sharepoint_access.scope import ReadScope, read_scope_for_request


def get_read_scope(user: dict = Depends(get_current_user)) -> ReadScope:
    return read_scope_for_request(user)


def require_collection_read(path_template: str) -> Callable[..., Any]:
    access = require_collection_access(path_template)

    def dep(request: Request, user: Any = Depends(access)) -> Any:
        collection_id = path_template.format(**request.path_params)
        if not read_scope_for_request(user).can_read_corpus(collection_id):
            raise HTTPException(status_code=404, detail="collection_not_found")
        return user

    return dep
