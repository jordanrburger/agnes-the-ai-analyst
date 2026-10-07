"""Per-agent sandbox template on the native docker provider (agent execution
profile, §E of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

`chat.docker_images` maps a template name to an image; a spawn that names a
mapped template runs that image, anything else runs `chat.docker_image`. The
apps-runner sidecar still enforces `CHAT_SANDBOX_IMAGE_PREFIX` on every image,
so the map can never reach outside the operator's allowlisted prefix.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.chat.config import load_chat_config
from tests.test_chat_docker_provider import ARGV, ENV, _fake_client, _provider, _session_dir


def _spawned_image(tmp_path: Path, template: str | None, images: dict | None) -> str:
    async def _run():
        client = _fake_client()
        prov = _provider(client, images=images or {})
        kw = {"sandbox_template": template} if template is not None else {}
        await prov.spawn(workdir=_session_dir(tmp_path), env=dict(ENV), argv=list(ARGV), **kw)
        _name, spec = client.up.await_args.args
        return spec["image"]

    return asyncio.run(_run())


def test_a_mapped_template_runs_its_image(tmp_path: Path):
    assert (
        _spawned_image(tmp_path, "python-heavy", {"python-heavy": "agnes-chat-sandbox:heavy"})
        == "agnes-chat-sandbox:heavy"
    )


def test_no_template_runs_the_default_image(tmp_path: Path):
    assert _spawned_image(tmp_path, None, {"python-heavy": "agnes-chat-sandbox:heavy"}) == "agnes-chat-sandbox:dev"


def test_an_unmapped_template_falls_back_to_the_default_image(tmp_path: Path):
    # The template may be meant for the kai engine only; the native provider
    # still has a sandbox to run, so it runs the default one.
    assert _spawned_image(tmp_path, "gpu", {"python-heavy": "agnes-chat-sandbox:heavy"}) == "agnes-chat-sandbox:dev"


def test_chat_config_reads_the_image_map(tmp_path: Path):
    y = tmp_path / "instance.yaml"
    y.write_text(
        "chat:\n"
        "  enabled: true\n"
        "  docker_images:\n"
        "    python-heavy: agnes-chat-sandbox:heavy\n"
        "    bad: ''\n"
        "    7: agnes-chat-sandbox:numeric-key\n"
    )
    cfg = load_chat_config(y)
    # Empty values are dropped; keys are coerced to strings.
    assert cfg.docker_images == {"python-heavy": "agnes-chat-sandbox:heavy", "7": "agnes-chat-sandbox:numeric-key"}


def test_chat_config_defaults_to_no_map(tmp_path: Path):
    y = tmp_path / "instance.yaml"
    y.write_text("chat:\n  enabled: true\n")
    assert load_chat_config(y).docker_images == {}
