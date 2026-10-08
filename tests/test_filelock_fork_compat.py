from importlib.metadata import version

import pytest

from connectors.sharepoint.crawler import _ConvertProcessPool


def test_forking_convert_pool_runs_on_a_filelock_without_the_fork_audit_hook():
    start_method = _ConvertProcessPool(1)._ctx.get_start_method()
    if start_method != "fork":
        pytest.skip(f"convert pool starts its children with {start_method!r}")
    major, minor = (int(part) for part in version("filelock").split(".")[:2])
    assert (major, minor) < (3, 30)
