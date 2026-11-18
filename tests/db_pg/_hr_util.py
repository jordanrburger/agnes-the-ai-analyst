from __future__ import annotations

import yaml


def write_settings(tmp_path, *, grace: int = 30, sources: dict | None = None, public_url: str | None = None) -> None:
    from app import instance_config

    directory: dict = {"sync": {"enabled": True, "departure_grace_days": grace}}
    if sources:
        directory["sources"] = sources
    config: dict = {"features": {"people": True}, "directory": directory}
    if public_url:
        config["server"] = {"public_url": public_url}
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(config))
    instance_config._instance_config = None
