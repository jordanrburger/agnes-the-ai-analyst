"""E2E-only SSRF allowance for the local OTLP sink — never shipped.

Agnes' outbound guard (``app.chat.webhook_delivery.validate_and_resolve``)
only connects to ``https`` URLs whose every resolved address is public, and
it deliberately has no dev bypass (the admin config and the webhook form
also insist on ``https://``). The E2E stack's sink is a plain-http container
on the compose network, so this file — mounted into the ``app`` container of
``tests/e2e/artifacts/docker-compose.yml`` and put on ``PYTHONPATH`` there —
wraps two functions of that module for EXACTLY the one hostname named in
``AGNES_E2E_OTLP_SINK_HOST`` (``otlp-sink``):

- ``validate_and_resolve`` returns the sink's compose-network address
  instead of refusing a private one;
- ``_pinned_url`` (the URL the sender actually connects to) keeps ``http``
  for that host, so ``https://otlp-sink:4318/v1/logs`` — which passes every
  real validation — is delivered to the sink without TLS.

Every other URL, including any other local or http one, still goes through
the unmodified functions; the demo seed's "a local http webhook is refused"
check keeps passing.

It lives in the test tree (excluded from the image by ``.dockerignore``), is
active only when the compose file mounts it, and patches the module lazily,
right after Python first imports it, so nothing else is imported early.
"""

import importlib.abc
import os
import socket
import sys
from urllib.parse import urlparse

_TARGET = "app.chat.webhook_delivery"
_SINK_HOST = os.environ.get("AGNES_E2E_OTLP_SINK_HOST", "").strip()


def _patch(module) -> None:
    original = module.validate_and_resolve

    def validate_and_resolve(url: str) -> str:
        parsed = urlparse(url)
        if _SINK_HOST and parsed.hostname == _SINK_HOST and parsed.scheme in ("http", "https"):
            return socket.gethostbyname(_SINK_HOST)
        return original(url)

    original_pinned = module._pinned_url

    def _pinned_url(original_url: str, pinned_ip: str) -> str:
        url = original_pinned(original_url, pinned_ip)
        if _SINK_HOST and urlparse(original_url).hostname == _SINK_HOST and url.startswith("https://"):
            url = "http://" + url[len("https://") :]
        return url

    validate_and_resolve.__doc__ = original.__doc__
    module.validate_and_resolve = validate_and_resolve
    module._pinned_url = _pinned_url


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname != _TARGET:
            return None
        sys.meta_path.remove(self)
        try:
            import importlib.util

            spec = importlib.util.find_spec(fullname)
        finally:
            sys.meta_path.insert(0, self)
        if spec is None or spec.loader is None:
            return spec
        loader = spec.loader
        exec_module = loader.exec_module

        def exec_and_patch(module):
            exec_module(module)
            _patch(module)

        loader.exec_module = exec_and_patch
        return spec


if _SINK_HOST:
    sys.meta_path.insert(0, _Finder())
