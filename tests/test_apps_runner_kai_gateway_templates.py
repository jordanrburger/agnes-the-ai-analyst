"""`KAI_SANDBOX_IMAGES` — per-template sandbox images on the kai sandbox gateway
(agent execution profile, §E of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

The engine sends `templateID` on every create. The gateway used to echo it and
always run `KAI_SANDBOX_IMAGE`; with `KAI_SANDBOX_IMAGES` (JSON name -> image)
configured it becomes an ALLOWLIST: a mapped template runs its image, the
default labels (`""`, `kai-sandbox`, `KAI_SANDBOX_DEFAULT_TEMPLATE` — default
`kai`) run the default image, anything else is refused `400` rather than
silently served the wrong sandbox. Warm-pool spares are containers of the
DEFAULT image, so only a default-image create may adopt one.
"""

from __future__ import annotations

import json

from services.apps_runner import kai_sandbox_gateway as gw
from tests.test_apps_runner_kai_gateway import (  # noqa: F401 — fixtures
    IMAGE,
    _create,
    _fill_pool,
    gateway,
    shared_credentials,
)

HEAVY = "registry.example/kai-sandbox-heavy:1.0.0"


def _images(monkeypatch, mapping) -> None:
    monkeypatch.setenv("KAI_SANDBOX_IMAGES", json.dumps(mapping))


def test_a_mapped_template_runs_its_image(gateway, monkeypatch):  # noqa: F811
    client, fake, *_ = gateway
    _images(monkeypatch, {"python-heavy": HEAVY})
    r = _create(client, templateID="python-heavy")
    assert r.status_code == 201, r.text
    assert fake.containers.run_calls[-1]["image"] == HEAVY
    assert r.json()["templateID"] == "python-heavy"


def test_the_default_labels_run_the_default_image(gateway, monkeypatch, shared_credentials):  # noqa: F811
    client, fake, *_ = gateway
    _images(monkeypatch, {"python-heavy": HEAVY})
    for template in ("kai", "kai-sandbox", ""):
        r = _create(client, templateID=template)
        assert r.status_code == 201, (template, r.text)
        assert fake.containers.run_calls[-1]["image"] == IMAGE


def test_the_default_label_is_configurable(gateway, monkeypatch):  # noqa: F811
    client, fake, *_ = gateway
    _images(monkeypatch, {"python-heavy": HEAVY})
    monkeypatch.setenv("KAI_SANDBOX_DEFAULT_TEMPLATE", "base")
    assert _create(client, templateID="base").status_code == 201
    assert fake.containers.run_calls[-1]["image"] == IMAGE
    # "kai" is no longer a default label once the operator renamed it.
    assert _create(client, templateID="kai").status_code == 400


def test_an_unknown_template_is_refused_not_served_the_default(gateway, monkeypatch):  # noqa: F811
    client, fake, *_ = gateway
    _images(monkeypatch, {"python-heavy": HEAVY})
    started = len(fake.containers.run_calls)
    r = _create(client, templateID="gpu")
    assert r.status_code == 400, r.text
    assert r.json()["code"] == 400 and "gpu" in r.json()["message"]
    assert len(fake.containers.run_calls) == started  # nothing was started


def test_without_a_map_every_template_is_a_label_as_before(gateway, monkeypatch):  # noqa: F811
    """Backward compatible: an operator who never set KAI_SANDBOX_IMAGES keeps
    today's behaviour, whatever label their engine sends."""
    client, fake, *_ = gateway
    monkeypatch.delenv("KAI_SANDBOX_IMAGES", raising=False)
    r = _create(client, templateID="anything-at-all")
    assert r.status_code == 201, r.text
    assert fake.containers.run_calls[-1]["image"] == IMAGE


def test_a_malformed_map_is_ignored_not_fatal(gateway, monkeypatch):  # noqa: F811
    client, fake, *_ = gateway
    monkeypatch.setenv("KAI_SANDBOX_IMAGES", "{not json")
    assert gw._cfg().images == {}
    assert _create(client, templateID="kai").status_code == 201


def test_a_template_create_never_adopts_a_default_image_spare(gateway, monkeypatch, shared_credentials):  # noqa: F811
    client, fake, *_ = gateway
    monkeypatch.setenv("KAI_SANDBOX_WARM_POOL", "1")
    _images(monkeypatch, {"python-heavy": HEAVY})
    (spare,) = _fill_pool(gateway)
    started = len(fake.containers.run_calls)

    r = _create(client, templateID="python-heavy")
    assert r.status_code == 201, r.text
    # A cold start of the template's image; the spare is still a spare.
    assert len(fake.containers.run_calls) == started + 1
    assert fake.containers.run_calls[-1]["image"] == HEAVY
    assert spare.renames == []

    # A default-image create still adopts it.
    body = _create(client, templateID="kai").json()
    assert spare.renames == ["agnes-kaisbx-" + body["sandboxID"]]
