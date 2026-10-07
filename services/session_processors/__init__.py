"""Pluggable session processors for the session-pipeline framework.

Each processor implements the SessionProcessor protocol from
services.session_pipeline.contract and lives in its own module here.

The PROCESSORS list + PROCESSORS_BY_NAME dict are populated lazily so that
processors needing runtime config (LLM extractor, instance config, etc.)
don't fail at import time when those aren't available — relevant for tests
and for instances where the LLM is intentionally unconfigured.
"""

from __future__ import annotations

import threading
from functools import lru_cache

from services.session_pipeline.contract import SessionProcessor
from services.session_processors.facets import build_facets_processor, facets_config_fingerprint
from services.session_processors.usage import UsageProcessor
from services.session_processors.verification import build_verification_processor


#: What each config-dependent processor in the registry was built from (see
#: ``facets_config_fingerprint``). A processor keeps the values it was built
#: with, so it is rebuilt when the current fingerprint differs.
_built_for: dict[str, object] = {}
_rebuild_lock = threading.Lock()


@lru_cache(maxsize=1)
def _build_registry() -> dict[str, SessionProcessor]:
    """Construct the registry once per process. Verification needs an LLM
    extractor which is built from instance config + env, so we delay until
    something actually asks for the registry — meaning admin endpoint or
    scheduler call, not test imports."""
    registry: dict[str, SessionProcessor] = {
        "usage": UsageProcessor(),
    }
    try:
        registry["verification"] = build_verification_processor()
    except Exception:
        # Verification needs an LLM; if construction fails (no API key,
        # bad config), the endpoint will report a clean 400 "unknown
        # processor" rather than a 500 at import time. The error is logged
        # by build_verification_processor.
        pass
    try:
        # Fingerprint first, so get_processor() does not rebuild (and discard)
        # a processor this build just made.
        fingerprint = facets_config_fingerprint()
        registry["facets"] = build_facets_processor()
        _built_for["facets"] = fingerprint
    except Exception:  # noqa: BLE001 - see _CONFIG_DEPENDENT_PROCESSORS
        # Off by default, and needs an LLM. A missing processor surfaces as a
        # clean "unknown processor" 400 from the admin endpoint rather than a
        # 500 at import time — same posture as verification above.
        pass
    return registry


#: Processors whose construction depends on runtime configuration, so a
#: failure to build one is not a durable fact about the process. `facets` is
#: off by default: the registry is built the first time anything asks for a
#: processor, which on most instances is while session analysis is still
#: disabled. Caching that absence means an operator can turn the feature on,
#: press "Run now", and be told the processor is unavailable until the API
#: container restarts — the config is live, the cache is not.
#:
#: `verification` is deliberately NOT here. Its construction depends only on
#: LLM credentials, which do not change under a running process, and
#: retrying it on every lookup would re-pay a failing build on a hot path.
_CONFIG_DEPENDENT_PROCESSORS = frozenset({"facets"})


#: Name -> builder, for the retry above.
_CONFIG_DEPENDENT_BUILDERS = {"facets": build_facets_processor}


_CONFIG_FINGERPRINTS = {"facets": lambda: facets_config_fingerprint()}


def get_processor(name: str) -> SessionProcessor | None:
    registry = _build_registry()
    if name not in _CONFIG_DEPENDENT_PROCESSORS:
        return registry.get(name)
    # Config-dependent: absent because the config said so LAST time, or built
    # from config that has since changed (model, per-run cap, `ai:` block,
    # on/off). Ask again; the build is cheap and makes no network call.
    builder = _CONFIG_DEPENDENT_BUILDERS.get(name)
    fingerprint = _CONFIG_FINGERPRINTS.get(name)
    if builder is None or fingerprint is None:
        return registry.get(name)
    with _rebuild_lock:
        try:
            current = fingerprint()
        except Exception:
            current = None
        if current is None:
            registry.pop(name, None)
            _built_for.pop(name, None)
            return None
        if registry.get(name) is None or _built_for.get(name) != current:
            try:
                registry[name] = builder()
            except Exception:
                registry.pop(name, None)
                _built_for.pop(name, None)
                return None
            _built_for[name] = current
        return registry.get(name)


def list_processor_names() -> list[str]:
    return sorted(_build_registry().keys())
