from __future__ import annotations

import base64
import json
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

NAME_RE = re.compile(r"^agnes-c-[0-9a-f]{12}$")
POOL = "agnes"
PROFILE = "agnes-computer"
PROXY_VARIABLES = frozenset({"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy"})
RESERVED_LABELS = frozenset({"uid"})
LABEL_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
BRAND_MAX = 48


class Share(BaseModel):
    source: str
    path: str
    readonly: bool = False


class ComputerSpec(BaseModel):
    kind: Literal["vm", "container"]
    image: str = Field(min_length=1)
    cpus: int = Field(ge=1)
    memory_mb: int = Field(ge=256)
    disk_gb: int = Field(ge=1)
    uid: int = Field(ge=1)
    access_token: str = Field(min_length=32)
    env: dict[str, str] = Field(default_factory=dict)
    shares: list[Share] = Field(default_factory=list)
    labels: dict[str, str] = Field(default_factory=dict)
    brand: str = ""
    launcher: bool = False

    @field_validator("brand")
    @classmethod
    def _brand_one_line(cls, value: str) -> str:
        return "".join(char for char in value if char.isprintable()).strip()[:BRAND_MAX]

    @field_validator("env")
    @classmethod
    def _proxy_only(cls, value: dict[str, str]) -> dict[str, str]:
        for key, val in value.items():
            if key not in PROXY_VARIABLES:
                raise ValueError(f"env variable {key} is not a proxy variable")
            if "\n" in val or "\r" in val:
                raise ValueError("env values are single-line")
        return value

    @field_validator("access_token")
    @classmethod
    def _token_single_line(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.~-]+", value):
            raise ValueError("access_token must be URL-safe")
        return value

    @field_validator("labels")
    @classmethod
    def _label_keys(cls, value: dict[str, str]) -> dict[str, str]:
        for key in value:
            if key in RESERVED_LABELS or not LABEL_KEY_RE.match(key):
                raise ValueError(f"bad label key {key}")
        return value


def home_volume(name: str) -> str:
    return f"{name}-home"


def _user_data(spec: ComputerSpec) -> str:
    lines = [f"COMPUTER_ACCESS_TOKEN={spec.access_token}", f"COMPUTER_UID={spec.uid}"]
    lines += [f"{key}={value}" for key, value in sorted(spec.env.items())]
    files = [
        {
            "path": "/etc/agnes-computer/env",
            "permissions": "0600",
            "owner": "root:root",
            "content": "\n".join(lines) + "\n",
        }
    ]
    if spec.brand:
        files.append(
            {
                "path": "/etc/agnes-computer/brand",
                "permissions": "0644",
                "owner": "root:root",
                "encoding": "b64",
                "content": base64.b64encode((spec.brand + "\n").encode()).decode(),
            }
        )
    if spec.launcher:
        files.append(
            {
                "path": "/etc/agnes-computer/launcher",
                "permissions": "0644",
                "owner": "root:root",
                "content": "1\n",
            }
        )
    document = {"write_files": files}
    return "#cloud-config\n" + json.dumps(document)


def render(spec: ComputerSpec, name: str) -> dict:
    vm = spec.kind == "vm"
    config: dict[str, str] = {f"user.agnes.{key}": value for key, value in spec.labels.items()}
    config.update(
        {
            "limits.cpu": str(spec.cpus),
            "limits.memory": f"{spec.memory_mb}MiB",
            "user.agnes.uid": str(spec.uid),
            "cloud-init.user-data": _user_data(spec),
        }
    )
    if not vm:
        config["security.nesting"] = "true"
        config["security.syscalls.intercept.mknod"] = "true"
        config["security.syscalls.intercept.setxattr"] = "true"

    devices: dict[str, dict[str, str]] = {}
    if vm:
        devices["root"] = {"type": "disk", "path": "/", "pool": POOL, "size": f"{spec.disk_gb}GiB"}
    devices["home"] = {"type": "disk", "pool": POOL, "source": home_volume(name), "path": "/home/agent"}
    for index, share in enumerate(spec.shares):
        device = {
            "type": "disk",
            "source": share.source,
            "path": share.path,
            "readonly": "true" if share.readonly else "false",
        }
        if not vm:
            device["shift"] = "true"
        devices[f"share{index}"] = device
    return {"config": config, "devices": devices}
