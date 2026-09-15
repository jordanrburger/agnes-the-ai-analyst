"""The one expected, user-facing CLI failure type, shared across the package.

Defined here (rather than in `__main__.py`, which several other modules in
this package are imported BY) so `registry.py` and `score.py` can raise it
too without creating an import cycle back through the CLI entry point.
`__main__.main` catches `BenchError` (and its subclasses) around every
subcommand and prints it cleanly, with no traceback.
"""

from __future__ import annotations


class BenchError(RuntimeError):
    """An expected, user-facing CLI failure. Printed cleanly, no traceback."""
