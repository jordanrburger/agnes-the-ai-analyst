from __future__ import annotations

import functools
import re
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.auth.dependencies import get_current_user
from app.instance_config import get_instance_brand, get_workspace_dir_name

router = APIRouter(tags=["setup"])

_GUIDE_PATH = Path(__file__).resolve().parent.parent / "setup_advanced.md"
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")


class SetupAdvancedGuide(BaseModel):
    markdown: str
    workspace_dir: str


@functools.cache
def _guide_template() -> str:
    return _GUIDE_PATH.read_text(encoding="utf-8")


def render_guide(*, brand: str, workspace_dir: str) -> str:
    values = {"brand": brand, "workspace_dir": workspace_dir}
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), _guide_template())


@router.get("/api/setup-advanced", response_model=SetupAdvancedGuide)
async def get_setup_advanced_guide(user: dict = Depends(get_current_user)):
    """The advanced setup guide as Markdown, with this instance's brand and
    local workspace folder name filled in."""
    workspace_dir = get_workspace_dir_name()
    return {
        "markdown": render_guide(brand=get_instance_brand(), workspace_dir=workspace_dir),
        "workspace_dir": workspace_dir,
    }
