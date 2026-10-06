from __future__ import annotations

from src.content_systems import resolve
from src.content_systems.render import Header
from src.content_systems.schema import payload_digest, validate_payload
from tests.content_systems.test_style_schema import _style

STYLE_REFS = ("agnes/plain@1", "agnes/terse@1")


def install_fake_styles(monkeypatch) -> tuple[str, str]:
    payloads = {"plain": validate_payload(_style()), "terse": validate_payload(_style(purpose="Be terse."))}
    original = resolve._starter

    def fake(slug, version):
        if slug in payloads:
            payload = payloads[slug]
            return resolve.ResolvedContentSystem(
                "starter", f"agnes/{slug}@{version}", payload_digest(payload), payload, Header("r", "p", "q")
            )
        return original(slug, version)

    monkeypatch.setattr(resolve, "_starter", fake)
    return STYLE_REFS
