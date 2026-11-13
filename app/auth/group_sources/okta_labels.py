from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.auth.group_sources import okta_config
from src.request_memo import memoized

ADDED_BY = "system:okta-sync"


def display_name(group: Mapping[str, Any]) -> str | None:
    name = str(group.get("name") or "")
    label = str(group.get("description") or "").strip()
    if group.get("created_by") != ADDED_BY or not name.startswith("okta:") or not label:
        return None
    prefix = memoized(("okta_group_prefix",), lambda: okta_config.load().group_prefix)
    shown = label[len(prefix) :] if prefix and label.lower().startswith(prefix.lower()) else label
    shown = shown.lstrip("_- \t") or label
    return shown[:1].upper() + shown[1:]


def group_label(group: Mapping[str, Any] | str | None) -> str:
    row: Mapping[str, Any] = group if isinstance(group, Mapping) else {"name": group or ""}
    name = str(row.get("name") or "")
    if not name.startswith("okta:"):
        return name
    return display_name(row) or _labels_by_name().get(name) or name


def _labels_by_name() -> dict[str, str]:
    def build() -> dict[str, str]:
        from src.repositories import user_groups_repo

        labels: dict[str, str] = {}
        for g in user_groups_repo().list_all() or []:
            shown = display_name(g)
            if shown:
                labels[str(g["name"])] = shown
        return labels

    return memoized(("okta_group_labels",), build)
