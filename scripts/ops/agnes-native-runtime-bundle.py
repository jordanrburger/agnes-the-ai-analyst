from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def run(args, timeout=300):
    result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=timeout)
    if result.returncode:
        raise ValueError("Native runtime bundle command failed: " + " ".join(args[:2]))
    return result.stdout


def validate_bundle(directory, app_metadata, expected_tag=None):
    manifest = json.loads((directory / "release.json").read_text())
    tag = manifest["sandbox_tag"]
    if not re.fullmatch(r"agnes-chat-sandbox:native-[0-9a-f]{64}", tag):
        raise ValueError("Unexpected sandbox tag")
    if expected_tag and expected_tag != tag:
        raise ValueError("Requested sandbox tag differs from the bundled release")
    env = dict(value.split("=", 1) for value in app_metadata["Config"].get("Env", []) if "=" in value)
    if env.get("AGNES_COMMIT_SHA") != manifest["application_revision"]:
        raise ValueError("Sandbox and application revisions differ")
    if manifest.get("platform") != "linux/amd64" or manifest.get("sandbox_contract") != "9":
        raise ValueError("Unsupported sandbox platform or contract")
    archive_path = directory / "sandbox.tar.gz"
    if archive_path.stat().st_size != manifest["sandbox_archive_bytes"]:
        raise ValueError("Sandbox archive size differs")
    with archive_path.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if actual != manifest["sandbox_archive_sha256"]:
        raise ValueError("Sandbox archive checksum differs")
    with tarfile.open(archive_path, "r:gz") as archive:
        records = json.load(archive.extractfile("manifest.json"))
        if len(records) != 1 or records[0]["RepoTags"] != [tag]:
            raise ValueError("Sandbox archive contains unexpected images")
        raw = archive.extractfile(records[0]["Config"]).read()
        if "sha256:" + hashlib.sha256(raw).hexdigest() != manifest["sandbox_config_digest"]:
            raise ValueError("Sandbox configuration digest differs")
        config = json.loads(raw)
    if config.get("architecture") != "amd64" or config.get("os") != "linux":
        raise ValueError("Sandbox configuration platform differs")
    return manifest, config


def verify_loaded(metadata, config, expected_digest):
    def execution_config(values):
        return {key: value for key, value in values.items() if value not in (None, "", False, [], {})}

    if (
        metadata["Id"] != expected_digest
        or metadata["Architecture"] != config["architecture"]
        or metadata["Os"] != config["os"]
        or execution_config(metadata["Config"]) != execution_config(config["config"])
        or metadata["RootFS"]["Layers"] != config["rootfs"]["diff_ids"]
    ):
        raise ValueError("Loaded sandbox does not match the release configuration and layers")


def main(image, expected_tag=None):
    metadata = json.loads(run(["docker", "image", "inspect", image]))[0]
    if (metadata["Config"].get("Labels") or {}).get("agnes.native-runtime.bundle") != "1":
        return 3
    with tempfile.TemporaryDirectory(prefix="agnes-native-bundle-") as temporary:
        directory = Path(temporary)
        container = run(["docker", "create", image, "true"]).strip()
        try:
            run(["docker", "cp", container + ":/opt/agnes-native-runtime/.", str(directory)])
        finally:
            run(["docker", "rm", container])
        manifest, config = validate_bundle(directory, metadata, expected_tag)
        run(["docker", "load", "--input", str(directory / "sandbox.tar.gz")], timeout=600)
        loaded = json.loads(run(["docker", "image", "inspect", manifest["sandbox_tag"]]))[0]
        verify_loaded(loaded, config, manifest["sandbox_config_digest"])
    print("Verified native runtime bundle loaded: " + manifest["sandbox_tag"])
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError):
        print("Native runtime bundle refused; do not start chat with an unverified image", file=sys.stderr)
        raise SystemExit(78) from None
