from src.computers import config


def test_defaults_and_overrides(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    s = config.settings()
    assert s.kind == "auto"
    assert (s.max_running, s.max_per_owner) == (0, 1)
    assert s.image.startswith("agnes-computer/")
    assert config.enabled() is False

    overlay = {"kind": "container", "max_running": 2}
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda section, key, default=None: overlay.get(key, default),
    )
    s = config.settings()
    assert s.kind == "container"
    assert s.max_running == 2
