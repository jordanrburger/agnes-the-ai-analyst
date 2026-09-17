"""Hold the issue-#2587 registry gate open for tests about what happens AFTER it.

:mod:`src.remote_attach_gate` put ``table_registry`` in front of every
``_remote_attach`` replay: a source with no registered ``query_mode='remote'``
row is never attached, whatever its extract says. That gate runs BEFORE the
extension / token-env allowlists, so a test written to prove an allowlist
refuses something would otherwise stop one step early — passing for the wrong
reason, or failing on a log line that never fires.

Tests whose subject is the allowlists (or the prewarm's install-path split)
therefore hold the gate open. The gate's own behaviour is guarded by
``tests/test_remote_attach_registry_gate.py``, which drives the real registry
through the repository factory; nothing here weakens it.

The two decision methods are patched rather than the registry read behind them,
because "every source is registered" has no honest value the loader could
return — it would have to be a set containing everything.
"""

from __future__ import annotations


def allow_every_remote_source(monkeypatch) -> None:
    """Make :class:`src.remote_attach_gate.RemoteAttachGate` say yes to every
    source and every table, for the duration of one test."""
    monkeypatch.setattr(
        "src.remote_attach_gate.RemoteAttachGate.allows",
        lambda self, source_name: True,
    )
    monkeypatch.setattr(
        "src.remote_attach_gate.RemoteAttachGate.allows_table",
        lambda self, source_name, table_name: True,
    )
