from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

INDEX_TYPES = {"application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json"}
IMAGE_TYPES = {"application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"}


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def read_document(command: str, reference: str, digest: str, *, missing_ok: bool = False) -> dict | None:
    result = subprocess.run(["crane", command, reference], capture_output=True, check=False, timeout=60)
    if result.returncode:
        error = result.stderr.decode("utf-8", errors="replace")
        codes = re.findall(r"\b([A-Z][A-Z_]+):", error)
        missing = len(codes) == 1 and codes[0] in {"MANIFEST_UNKNOWN", "NAME_UNKNOWN"}
        refused = re.search(
            r"\b(?:unauthorized|denied|authentication|forbidden|deadline|timeout|connection|unavailable|TLS|x509|certificate|EOF|401|403|429|5\d\d)\b|timed out",
            error,
            re.IGNORECASE,
        )
        if missing_ok and missing and not refused:
            return None
        raise ValueError("Sandbox base registry metadata could not be verified")
    require(len(result.stdout) <= 2 * 1024 * 1024, "Sandbox base registry metadata is oversized")
    for raw in (result.stdout, result.stdout.removesuffix(b"\n")):
        if "sha256:" + hashlib.sha256(raw).hexdigest() == digest:
            value = json.loads(raw)
            require(isinstance(value, dict), "Sandbox base registry metadata is not an object")
            return value
    raise ValueError("Sandbox base registry content digest differs")


def index_children(index: dict) -> dict[str, str]:
    require(
        index.get("schemaVersion") == 2 and index.get("mediaType") in INDEX_TYPES,
        "Sandbox base is not a platform index",
    )
    manifests = index.get("manifests")
    require(isinstance(manifests, list) and 1 <= len(manifests) <= 100, "Sandbox base platform index is invalid")
    assert isinstance(manifests, list)
    children = {}
    for architecture in ("amd64", "arm64"):
        selected = [
            row
            for row in manifests
            if isinstance(row, dict)
            and isinstance(row.get("platform"), dict)
            and row["platform"].get("os") == "linux"
            and row["platform"].get("architecture") == architecture
        ]
        require(len(selected) == 1, "Sandbox base must contain exactly one Linux image for each supported architecture")
        digest = selected[0].get("digest")
        require(
            isinstance(digest, str) and re.fullmatch(r"sha256:[a-f0-9]{64}", digest),
            "Sandbox base child digest is invalid",
        )
        assert isinstance(digest, str)
        children[architecture] = digest
    return children


def mirror(dockerfile: Path, registry: str | None = None, *, verify_only: bool = False) -> dict:
    source = dockerfile.read_text()
    defaults = re.findall(r"(?m)^ARG AGNES_SANDBOX_BASE_IMAGE=(\S+)$", source)
    require(len(defaults) == 1, "Sandbox Dockerfile must declare one private base default")
    if registry is None:
        registry = defaults[0].rsplit("/python:", 1)[0]
    require(
        re.fullmatch(r"[a-z0-9-]+-docker\.pkg\.dev/[a-z][a-z0-9-]*/[a-z0-9._-]+", registry),
        "Invalid configured registry",
    )
    require(
        re.findall(r"(?m)^FROM (\S+)(?:\s+AS\s+\S+)?$", source) == ["${AGNES_SANDBOX_BASE_IMAGE}"],
        "Sandbox Dockerfile must use its private base argument",
    )
    matched = re.fullmatch(
        re.escape(registry) + r"/python:[A-Za-z0-9][A-Za-z0-9_.-]{0,127}@(sha256:[a-f0-9]{64})", defaults[0]
    )
    require(matched is not None, "Sandbox base must belong to the configured registry and carry an immutable digest")
    assert matched is not None
    digest = matched.group(1)
    target = defaults[0].split("@", 1)[0]
    upstream = "europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream/python@" + digest
    index = read_document("manifest", target, digest, missing_ok=not verify_only)
    copied = index is None
    if copied:
        require(not verify_only, "Distributed sandbox base is missing; publish it through the release owner")
        original = read_document("manifest", upstream, digest)
        assert original is not None
        index_children(original)
        result = subprocess.run(
            ["crane", "copy", "--jobs=2", "--no-clobber", upstream, target],
            capture_output=True,
            check=False,
            timeout=600,
        )
        require(result.returncode == 0, "Sandbox base registry copy failed")
        index = read_document("manifest", target, digest)
    assert index is not None
    children = index_children(index)
    for architecture, child in children.items():
        reference = registry + "/python@" + child
        manifest = read_document("manifest", reference, child)
        assert manifest is not None
        require(
            manifest.get("schemaVersion") == 2 and manifest.get("mediaType") in IMAGE_TYPES,
            "Sandbox base child is not an image manifest",
        )
        config = manifest.get("config")
        require(
            isinstance(config, dict)
            and isinstance(config.get("digest"), str)
            and re.fullmatch(r"sha256:[a-f0-9]{64}", config["digest"]),
            "Sandbox base configuration digest is invalid",
        )
        assert isinstance(config, dict)
        values = read_document("config", reference, config["digest"])
        assert values is not None
        require(
            values.get("os") == "linux" and values.get("architecture") == architecture,
            "Sandbox base child architecture differs",
        )
    return {"base": defaults[0], "copied": copied, "children": children}


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify the immutable distributed sandbox Python base")
    parser.add_argument("--registry")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument(
        "--dockerfile", type=Path, default=Path("app/initial_workspace_default/docker-sandbox/Dockerfile")
    )
    args = parser.parse_args()
    try:
        print(json.dumps(mirror(args.dockerfile, args.registry, verify_only=args.verify_only), sort_keys=True))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Private sandbox base delivery failed; application publication refused", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
