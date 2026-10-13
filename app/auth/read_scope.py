from __future__ import annotations

from fastapi import Depends

from app.auth.dependencies import get_current_user
from src.sharepoint_access.scope import ReadScope, read_scope_for_request


def get_read_scope(user: dict = Depends(get_current_user)) -> ReadScope:
    return read_scope_for_request(user)
