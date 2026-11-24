from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.admin_sharepoint import _require_sharepoint_enabled
from app.auth.access import require_admin
from connectors.sharepoint.settings import server_certificate_envs

router = APIRouter(
    prefix="/api/admin/sharepoint",
    tags=["admin"],
    dependencies=[Depends(_require_sharepoint_enabled)],
)


class ServerCredentials(BaseModel):
    certificate_envs: list[str]


@router.get("/server-credentials", response_model=ServerCredentials)
def server_credentials(_user: dict = Depends(require_admin)) -> ServerCredentials:
    """Names of the server environment variables that hold a usable SharePoint
    certificate, default first, so the connect wizard offers the server
    certificate only where one exists. Never a value."""
    return ServerCredentials(certificate_envs=server_certificate_envs())
