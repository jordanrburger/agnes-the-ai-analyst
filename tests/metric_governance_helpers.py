from __future__ import annotations

from app import instance_config


def enable_metric_governance(monkeypatch) -> None:
    original = instance_config.get_value

    def patched(*keys, default=None):
        if keys == ("features", "metric_governance_enabled"):
            return True
        return original(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", patched)
