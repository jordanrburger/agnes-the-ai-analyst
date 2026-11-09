from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import re
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path

APP_REPOSITORY = "ghcr.io/keboola/agnes-the-ai-analyst"


def validate_candidate(image, revision, metadata):
    if not re.fullmatch(re.escape(APP_REPOSITORY) + r"@sha256:[0-9a-f]{64}", image):
        raise ValueError("An immutable application digest is required")
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("A complete revision is required")
    values = dict(value.split("=", 1) for value in metadata["Config"].get("Env", []) if "=" in value)
    if values.get("AGNES_COMMIT_SHA") != revision:
        raise ValueError("Application image revision does not match")
    if (metadata["Os"], metadata["Architecture"]) != ("linux", "amd64"):
        raise ValueError("This rollout requires linux/amd64 images")
    return values.get("AGNES_VERSION")


def run(argv, timeout=300):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        raise ValueError("Release command failed: " + " ".join(argv[:2]) + "; output withheld")
    return result.stdout


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_identity(path, tag):
    with tarfile.open(path, "r:gz") as archive:
        source = archive.extractfile("manifest.json")
        if source is None:
            raise ValueError("Docker save manifest missing")
        records = json.load(source)
        if len(records) != 1 or records[0]["RepoTags"] != [tag]:
            raise ValueError("Release must contain exactly the selected sandbox tag")
        config = archive.extractfile(records[0]["Config"])
        if config is None:
            raise ValueError("Sandbox configuration missing")
        content = config.read()
        return "sha256:" + hashlib.sha256(content).hexdigest()


def prepare_cli_artifact(context, source):
    spec = importlib.util.spec_from_file_location("native_cli_artifact", context / "cli_artifact.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.prepare(source, context / "cli-wheel")


def build(image, revision, output):
    if not re.fullmatch(re.escape(APP_REPOSITORY) + r"@sha256:[0-9a-f]{64}", image):
        raise ValueError("An immutable application digest is required")
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("A complete revision is required")
    output.mkdir(mode=0o700)
    run(["docker", "pull", "--platform", "linux/amd64", image], timeout=1200)
    metadata = json.loads(run(["docker", "image", "inspect", image]))[0]
    version = validate_candidate(image, revision, metadata)
    run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--entrypoint",
            "python",
            image,
            "-c",
            "from pathlib import Path; assert Path('/app/scripts/ops/prepare_chat_runtime.py').is_file(); assert Path('/opt/agnes-host/scripts/ops/agnes-native-runtime-bundle.py').is_file(); from app.chat import runtime_handoff, runtime_workspace",
        ],
        timeout=120,
    )
    tag = "agnes-chat-sandbox:build-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="agnes-release-") as temporary:
        context = Path(temporary) / "context"
        context.mkdir()
        distribution = Path(temporary) / "dist"
        distribution.mkdir()
        container = run(["docker", "create", image, "true"]).strip()
        try:
            run(
                [
                    "docker",
                    "cp",
                    container + ":/app/app/initial_workspace_default/docker-sandbox/.",
                    str(context),
                ]
            )
            run(["docker", "cp", container + ":/app/dist/.", str(distribution)])
        finally:
            run(["docker", "rm", container])
        cli_artifact = prepare_cli_artifact(context, distribution)
        if cli_artifact is None:
            raise ValueError("Native release requires the application CLI wheel")
        run(
            [
                "docker",
                "build",
                "--platform",
                "linux/amd64",
                "--label",
                "agnes.migration.source=" + revision,
                "--build-arg",
                "AGNES_CLI_WHEEL_SHA256=" + cli_artifact["sha256"],
                "--build-arg",
                "AGNES_CLI_WHEEL_FILENAME=" + cli_artifact["filename"],
                "--build-arg",
                "AGNES_CLI_WHEEL_VERSION=" + cli_artifact["version"],
                "--tag",
                tag,
                str(context),
            ],
            timeout=1800,
        )
    sandbox = json.loads(run(["docker", "image", "inspect", tag]))[0]
    temporary_tag = tag
    tag = "agnes-chat-sandbox:native-" + sandbox["Id"].removeprefix("sha256:")
    run(["docker", "tag", temporary_tag, tag])
    run(["docker", "image", "rm", temporary_tag])
    labels = sandbox["Config"].get("Labels") or {}
    if (sandbox["Os"], sandbox["Architecture"]) != ("linux", "amd64") or labels.get(
        "agnes.chat-sandbox.contract"
    ) != "11":
        raise ValueError("Unsupported native sandbox contract")
    if any(labels.get("agnes.cli-wheel." + key) != cli_artifact[key] for key in ("sha256", "filename", "version")):
        raise ValueError("Native sandbox CLI artifact differs")
    run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--memory",
            "2g",
            "--cpus",
            "1",
            "--pids-limit",
            "512",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--user",
            "65534:65534",
            "--env",
            "PATH=/opt/agnes-cli/venv/bin:/usr/local/bin:/usr/bin:/bin",
            "--env",
            "VIRTUAL_ENV=/opt/agnes-cli/venv",
            "--entrypoint",
            "/opt/agnes-cli/venv/bin/python",
            tag,
            "-c",
            "import claude_agent_sdk, mcp, sqlglot, runpy, subprocess; from importlib.metadata import version; subprocess.run(['/usr/local/bin/python3', '-c', 'import importlib.util; assert importlib.util.find_spec(\"cli\") is None; assert importlib.util.find_spec(\"app\") is None'], check=True); a=runpy.run_path('/opt/agnes-cli/cli_artifact.py'); assert a['verify_installed']('"
            + cli_artifact["sha256"]
            + "'); import app.chat.relay, cli.main; print(version('agnes-the-ai-analyst'))",
        ],
        timeout=120,
    )
    archive = output / "sandbox.tar.gz"
    temporary_archive = output / "sandbox.tar.gz.partial"
    with (
        temporary_archive.open("xb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed,
    ):
        process = subprocess.Popen(["docker", "save", tag], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            while chunk := process.stdout.read(1024 * 1024):
                compressed.write(chunk)
            if process.wait(timeout=120):
                raise ValueError("Sandbox export failed")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    temporary_archive.rename(archive)
    manifest = {
        "format": 1,
        "application_image": image,
        "application_revision": revision,
        "application_version": version,
        "platform": "linux/amd64",
        "sandbox_tag": tag,
        "sandbox_image_id": sandbox["Id"],
        "sandbox_config_digest": archive_identity(archive, tag),
        "sandbox_archive_sha256": digest(archive),
        "sandbox_archive_bytes": archive.stat().st_size,
        "sandbox_contract": labels["agnes.chat-sandbox.contract"],
        "cli_artifact": cli_artifact,
        "checks": {
            "application_revision": True,
            "migration_imports": True,
            "offline_sdk_imports": True,
            "offline_cli_identity": True,
        },
        "native_load_rehearsal": False,
        "production_ready": False,
    }
    with (output / "release.json").open("x") as stream:
        json.dump(manifest, stream, indent=2)
        stream.write("\n")
    return manifest


def publish_variant(bundle, reference):
    if not re.fullmatch(re.escape(APP_REPOSITORY) + r":native-runtime-[0-9]+-[0-9]+", reference):
        raise ValueError("A dedicated native-runtime release tag is required")
    manifest = json.loads((bundle / "release.json").read_text())
    if digest(bundle / "sandbox.tar.gz") != manifest["sandbox_archive_sha256"]:
        raise ValueError("Sandbox archive checksum changed")
    dockerfile = bundle / "Dockerfile"
    dockerfile.write_text(
        "FROM " + manifest["application_image"] + "\n"
        "COPY release.json sandbox.tar.gz /opt/agnes-native-runtime/\n"
        'LABEL agnes.native-runtime.bundle="1"\n'
    )
    run(["docker", "build", "--platform", "linux/amd64", "--tag", reference, str(bundle)], timeout=1200)
    run(["docker", "push", reference], timeout=1200)
    metadata = json.loads(run(["docker", "image", "inspect", reference]))[0]
    refs = [value for value in metadata.get("RepoDigests", []) if value.startswith(APP_REPOSITORY + "@sha256:")]
    if len(refs) != 1:
        raise ValueError("Published variant digest could not be resolved uniquely")
    result = {
        **manifest,
        "base_application_image": manifest["application_image"],
        "application_image": refs[0],
        "application_tag": reference.rsplit(":", 1)[1],
        "managed_image_tag": reference.rsplit(":", 1)[1] + "@" + refs[0].split("@", 1)[1],
    }
    (bundle / "deployment-release.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Build one immutable native runtime release artifact without deployment"
    )
    parser.add_argument("--image", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--publish-as")
    args = parser.parse_args()
    result = build(args.image, args.revision, args.output_dir)
    if args.publish_as:
        result = publish_variant(args.output_dir, args.publish_as)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
