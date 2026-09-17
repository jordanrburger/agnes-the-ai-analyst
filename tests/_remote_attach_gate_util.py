"""Hold the issue-#2587 registry gate open for tests about what happens AFTER it.

:mod:`src.remote_attach_gate` put ``table_registry`` in front of every
``_remote_attach`` replay: a source with no registered ``query_mode='remote'``
row is never attached, whatever its extract says. That gate runs BEFORE the
extension / token-env allowlists, so a test written to prove an allowlist
refuses something would otherwise stop one step early — passing for the wrong
reason, or failing on a log line that never fires.

Tests whose subject is the allowlists (or the prewarm's install-path split)
therefore stub the registry lookup to say "yes, still registered". The gate's
own behaviour is guarded by ``tests/test_remote_attach_registry_gate.py``;
nothing here weakens it.
"""

from __future__ import annotations


class _EveryRegisteredSource(frozenset):
    """Answers ``in`` with True for any source. The gate asks nothing else."""

    def __contains__(self, item: object) -> bool:
        return True


def allow_every_remote_source(monkeypatch) -> None:
    """Make :func:`src.remote_attach_gate.registered_remote_sources` claim every
    source is still registered, for the duration of one test."""
    monkeypatch.setattr(
        "src.remote_attach_gate.registered_remote_sources",
        lambda: _EveryRegisteredSource(),
    )
