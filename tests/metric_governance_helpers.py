from __future__ import annotations

import yaml

from app import instance_config
from app.secrets import _state_dir


def enable_metric_governance(monkeypatch) -> None:
    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    overlay_path = _state_dir() / "instance.yaml"
    overlay_path.parent.mkdir(parents=True, exist_ok=True)
    overlay = yaml.safe_load(overlay_path.read_text()) if overlay_path.exists() else None
    overlay = overlay or {}
    overlay.setdefault("features", {})["metric_governance_enabled"] = True
    overlay_path.write_text(yaml.safe_dump(overlay))
