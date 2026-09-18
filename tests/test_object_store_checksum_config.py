"""Tests for `S3ObjectStore`'s botocore checksum ``Config`` guard.

botocore >= 1.36 defaults to flexible checksums
(``request_checksum_calculation="when_supported"``), which makes boto3 add
an ``x-amz-checksum-crc32`` header to every request. GCS's S3-interoperability
endpoint (``storage.googleapis.com``) rejects that header — every
``PutObject`` fails with ``ClientError (SignatureDoesNotMatch) ... Invalid
argument``. `S3ObjectStore.__init__` must build its boto3 client with both
checksum knobs pinned to ``"when_required"`` (the pre-1.36 behavior), and
must still build a working client on a botocore old enough that ``Config``
does not recognize those two keys.

Pure unit tests against a fake ``boto3`` module — no FastAPI app involved,
same shape as the sibling suite in ``tests/test_object_store.py``.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import src.object_store as object_store_mod
from src.object_store import S3ObjectStore


def _fake_client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(object_store_mod, "boto3", MagicMock(client=MagicMock(return_value=client)))
    return client


def test_client_built_with_checksum_config_when_required(monkeypatch):
    _fake_client(monkeypatch)

    S3ObjectStore(bucket="b", prefix="p")

    _, kwargs = object_store_mod.boto3.client.call_args
    config = kwargs["config"]
    assert config.request_checksum_calculation == "when_required"
    assert config.response_checksum_validation == "when_required"


def test_checksum_config_present_alongside_endpoint_and_region(monkeypatch):
    _fake_client(monkeypatch)

    S3ObjectStore(
        bucket="b",
        prefix="p",
        endpoint_url="https://storage.googleapis.com",
        region="auto",
    )

    _, kwargs = object_store_mod.boto3.client.call_args
    assert kwargs["endpoint_url"] == "https://storage.googleapis.com"
    assert kwargs["region_name"] == "auto"
    assert kwargs["config"].request_checksum_calculation == "when_required"
    assert kwargs["config"].response_checksum_validation == "when_required"


def test_client_still_built_when_config_rejects_checksum_kwargs_typeerror(monkeypatch):
    """A botocore older than 1.36 does not recognize these two Config keys
    and raises TypeError — client construction must still succeed, falling
    back to a Config without them."""
    _fake_client(monkeypatch)
    calls: list[dict] = []

    class _FakeConfig:
        def __init__(self, **kwargs):
            calls.append(kwargs)
            if "request_checksum_calculation" in kwargs:
                raise TypeError("Got unexpected keyword argument 'request_checksum_calculation'")
            self.kwargs = kwargs

    monkeypatch.setattr("botocore.config.Config", _FakeConfig)

    store = S3ObjectStore(bucket="b", prefix="p")

    assert store is not None
    _, kwargs = object_store_mod.boto3.client.call_args
    assert isinstance(kwargs["config"], _FakeConfig)
    # First attempt carried the checksum kwargs and raised; the fallback
    # attempt built a bare Config() with none of them.
    assert any("request_checksum_calculation" in c for c in calls)
    assert any(c == {} for c in calls)


def test_client_still_built_when_config_rejects_checksum_kwargs_valueerror(monkeypatch):
    """Same guard, ValueError variant — some botocore version could accept
    the keyword but reject the value."""
    _fake_client(monkeypatch)

    class _FakeConfig:
        def __init__(self, **kwargs):
            if "request_checksum_calculation" in kwargs:
                raise ValueError("invalid value for request_checksum_calculation")
            self.kwargs = kwargs

    monkeypatch.setattr("botocore.config.Config", _FakeConfig)

    store = S3ObjectStore(bucket="b", prefix="p")

    assert store is not None
    _, kwargs = object_store_mod.boto3.client.call_args
    assert isinstance(kwargs["config"], _FakeConfig)
