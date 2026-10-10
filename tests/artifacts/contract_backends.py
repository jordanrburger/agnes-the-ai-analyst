from __future__ import annotations

import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from src.object_store import ObjectStore


@dataclass(frozen=True)
class ContractBackend:
    name: str
    make: Callable[[Path], ObjectStore]
    skip_reason: str | None = None
    large_listing: bool = False


def _make_local(tmp_path: Path) -> ObjectStore:
    from src.artifacts.store_local import LocalDiskObjectStore

    return LocalDiskObjectStore(tmp_path / "store", prefix="agnes/artifacts")


_S3_ENV = ("AGNES_TEST_S3_ENDPOINT", "AGNES_TEST_S3_BUCKET", "AGNES_TEST_S3_ACCESS_KEY", "AGNES_TEST_S3_SECRET_KEY")


def _s3_skip_reason() -> str | None:
    missing = [name for name in _S3_ENV if not os.environ.get(name)]
    if missing:
        return f"set {', '.join(missing)} to run the contract suite against a real S3 store (SeaweedFS)"
    from src import object_store

    if object_store.boto3 is None:
        return "boto3 is not installed"
    return None


def _make_s3(tmp_path: Path) -> ObjectStore:
    from src.object_store import S3ObjectStore

    return S3ObjectStore(
        bucket=os.environ["AGNES_TEST_S3_BUCKET"],
        prefix=f"agnes-contract/{uuid.uuid4().hex}",
        endpoint_url=os.environ["AGNES_TEST_S3_ENDPOINT"],
        region=os.environ.get("AGNES_TEST_S3_REGION") or "us-east-1",
        access_key=os.environ["AGNES_TEST_S3_ACCESS_KEY"],
        secret_key=os.environ["AGNES_TEST_S3_SECRET_KEY"],
    )


def _make_gcs_fake(tmp_path: Path) -> ObjectStore:
    from src.artifacts.store_gcs import GcsObjectStore
    from tests.artifacts.gcs_fake import FakeClient

    return GcsObjectStore(bucket="contract", prefix="agnes/artifacts", client=FakeClient())


def _gcs_skip_reason() -> str | None:
    if not os.environ.get("AGNES_TEST_GCS_BUCKET"):
        return "set AGNES_TEST_GCS_BUCKET to run the contract suite against a real GCS bucket"
    from src.artifacts.store_gcs import gcs_library_available

    if not gcs_library_available():
        return "google-cloud-storage is not installed"
    return None


def _make_gcs_real(tmp_path: Path) -> ObjectStore:
    from src.artifacts.store_gcs import GcsObjectStore

    return GcsObjectStore(bucket=os.environ["AGNES_TEST_GCS_BUCKET"], prefix=f"agnes-contract/{uuid.uuid4().hex}")


CONTRACT_BACKENDS: list[ContractBackend] = [
    ContractBackend(name="local", make=_make_local, large_listing=True),
    ContractBackend(name="s3", make=_make_s3, skip_reason=_s3_skip_reason()),
    ContractBackend(name="gcs-fake", make=_make_gcs_fake, large_listing=True),
    ContractBackend(name="gcs-real", make=_make_gcs_real, skip_reason=_gcs_skip_reason()),
]
