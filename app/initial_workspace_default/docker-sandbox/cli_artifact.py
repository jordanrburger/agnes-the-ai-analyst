from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import importlib.machinery
import importlib.metadata
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import zipfile
from pathlib import Path

PROJECT = "agnes-the-ai-analyst"
MARKER = Path("/opt/agnes-cli/installed.json")
PREFIX = Path("/opt/agnes-cli/venv")
MAX_RECORD = 4 * 1024 * 1024
MAX_FILES = 10000
MAX_BYTES = 128 * 1024 * 1024


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def wheel_metadata(path: Path) -> dict:
    if not re.fullmatch(r"agnes_the_ai_analyst-[A-Za-z0-9_.+!-]+-py3-none-any\.whl", path.name):
        raise ValueError("Unsupported CLI wheel filename")
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.endswith(".dist-info/METADATA")]
        if len(names) != 1 or archive.getinfo(names[0]).file_size > 65536:
            raise ValueError("Bounded CLI wheel metadata required")
        from email.parser import Parser

        metadata = Parser().parsestr(archive.read(names[0]).decode())
    version = metadata.get("Version", "")
    if metadata.get("Name") != PROJECT or not re.fullmatch(r"[A-Za-z0-9_.+!-]{1,128}", version):
        raise ValueError("CLI wheel distribution differs")
    return {"filename": path.name, "sha256": sha256(path), "version": version}


def prepare(source: Path, target: Path) -> dict | None:
    target.mkdir(parents=True, exist_ok=True)
    for path in target.iterdir():
        if path.name != ".keep":
            if not path.is_file() or path.is_symlink():
                raise ValueError("Unexpected CLI build input")
            path.unlink()
    wheels = sorted(source.glob("*.whl"))
    if not wheels:
        return None
    selected = wheels[-1]
    if not selected.is_file() or selected.is_symlink():
        raise ValueError("Regular CLI artifact required")
    metadata = wheel_metadata(selected)
    shutil.copyfile(selected, target / selected.name)
    if sha256(target / selected.name) != metadata["sha256"]:
        raise ValueError("CLI artifact changed while preparing")
    (target / "artifact.json").write_text(json.dumps(metadata, sort_keys=True, separators=(",", ":")) + "\n")
    return metadata


def prefix_layout(prefix: Path) -> dict:
    return sysconfig.get_paths(scheme="venv", vars={"base": str(prefix), "platbase": str(prefix)})


def installation_record(artifact: dict, *, record: Path | None = None, prefix: Path | None = None) -> dict:
    prefix = Path(sys.prefix) if prefix is None else prefix
    layout = prefix_layout(prefix)
    if record is None:
        distributions = [
            candidate
            for candidate in importlib.metadata.distributions(path=[layout["purelib"]])
            if candidate.metadata.get("Name") == PROJECT
        ]
        if len(distributions) != 1:
            raise ValueError("One installed CLI distribution required")
        distribution = distributions[0]
    else:
        distribution = importlib.metadata.PathDistribution(record.parent)
    if distribution.metadata.get("Name") != PROJECT or distribution.version != artifact["version"]:
        raise ValueError("Installed CLI version differs")
    entries = [
        entry for entry in distribution.entry_points if entry.group == "console_scripts" and entry.name == "agnes"
    ]
    if len(entries) != 1 or entries[0].value != "cli.main:main":
        raise ValueError("CLI console entry point differs")
    records = [
        path for path in distribution.files or [] if path.name == "RECORD" and path.parent.name.endswith(".dist-info")
    ]
    if len(records) != 1:
        raise ValueError("Installed CLI record missing")
    record = Path(str(distribution.locate_file(records[0]))).resolve(strict=True)
    root = Path(str(distribution.locate_file(""))).resolve(strict=True)
    executable = Path(layout["scripts"]) / "agnes"
    interpreter = Path(layout["scripts"]) / "python"
    return {
        **artifact,
        "format": 1,
        "prefix": str(prefix.resolve(strict=True)),
        "base_prefix": str(Path(sys.base_prefix).resolve(strict=True)),
        "interpreter": str(interpreter),
        "interpreter_target": str(interpreter.resolve(strict=True)),
        "interpreter_sha256": sha256(interpreter),
        "venv_config_sha256": sha256(prefix / "pyvenv.cfg"),
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}",
        "distribution_root": str(root),
        "record": str(record),
        "record_sha256": sha256(record),
        "executable": str(executable.resolve(strict=True)),
        "executable_sha256": sha256(executable),
        "entry_point": entries[0].value,
    }


def regular(path: Path, *, maximum: int, owner: int) -> os.stat_result:
    information = path.lstat()
    if not stat.S_ISREG(information.st_mode) or information.st_uid != owner or information.st_mode & 0o022:
        raise ValueError("Trusted regular CLI file required")
    if information.st_size > maximum:
        raise ValueError("CLI file size limit")
    return information


def verify_installed(expected: str, *, marker: Path = MARKER, owner: int = 0, prefix: Path = PREFIX) -> bool:
    try:
        if not re.fullmatch(r"[a-f0-9]{64}", expected):
            return False
        info = regular(marker, maximum=8192, owner=owner)
        if info.st_mode & 0o222:
            return False
        directory = marker.parent.lstat()
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != owner or directory.st_mode & 0o022:
            return False
        identity = json.loads(marker.read_text())
        if (
            not isinstance(identity, dict)
            or identity.get("format") != 1
            or identity.get("sha256") != expected
            or identity.get("entry_point") != "cli.main:main"
        ):
            return False
        prefix = prefix.resolve(strict=True)
        layout = prefix_layout(prefix)
        if identity.get("prefix") != str(prefix) or identity.get("base_prefix") != str(
            Path(sys.base_prefix).resolve(strict=True)
        ):
            return False
        if identity.get("python_version") != f"{sys.version_info.major}.{sys.version_info.minor}":
            return False
        root = Path(identity["distribution_root"])
        record = Path(identity["record"])
        executable = Path(identity["executable"])
        if root != Path(layout["purelib"]).resolve(strict=True) or not root.is_relative_to(prefix):
            return False
        if not record.is_relative_to(root) or executable != Path(layout["scripts"]) / "agnes":
            return False
        configuration = prefix / "pyvenv.cfg"
        regular(configuration, maximum=8192, owner=owner)
        if sha256(configuration) != identity["venv_config_sha256"]:
            return False
        if "include-system-site-packages = true" not in configuration.read_text().splitlines():
            return False
        interpreter = Path(layout["scripts"]) / "python"
        information = interpreter.lstat()
        if information.st_uid != owner or not (stat.S_ISREG(information.st_mode) or stat.S_ISLNK(information.st_mode)):
            return False
        target = interpreter.resolve(strict=True)
        regular(target, maximum=16 * 1024 * 1024, owner=owner)
        if (
            identity.get("interpreter") != str(interpreter)
            or identity.get("interpreter_target") != str(target)
            or identity.get("interpreter_sha256") != sha256(target)
            or sha256(target) != sha256(Path(sys.executable).resolve(strict=True))
        ):
            return False
        regular(record, maximum=MAX_RECORD, owner=owner)
        regular(executable, maximum=MAX_BYTES, owner=owner)
        if sha256(record) != identity["record_sha256"] or sha256(executable) != identity["executable_sha256"]:
            return False
        active = Path(sys.prefix).resolve(strict=True) == prefix
        environment_path = str(Path(layout["scripts"])) + os.pathsep + os.environ.get("PATH", "")
        if Path(shutil.which("agnes", path=environment_path) or "").resolve() != executable:
            return False
        search_path = list(sys.path)
        if not active:
            global_packages = {sysconfig.get_path("purelib"), sysconfig.get_path("platlib")}
            positions = [index for index, value in enumerate(search_path) if value in global_packages]
            if not positions:
                return False
            search_path.insert(min(positions), str(root))
        for name in ("cli", "app"):
            spec = importlib.machinery.PathFinder.find_spec(name, search_path)
            if (
                spec is None
                or spec.origin is None
                or Path(spec.origin).resolve(strict=True) != root / name / "__init__.py"
            ):
                return False
        consumed = 0
        checked_directories = set()
        seen = set()
        rows = list(csv.reader(io.StringIO(record.read_text())))
        if not rows or len(rows) > MAX_FILES:
            return False
        for entry in rows:
            if len(entry) != 3:
                return False
            name, checksum, size = entry
            relative = Path(name)
            if relative.is_absolute():
                return False
            path = root / relative
            resolved = path.resolve(strict=True)
            if resolved in seen or not resolved.is_relative_to(prefix):
                return False
            seen.add(resolved)
            if ".." in relative.parts and resolved != executable:
                return False
            for parent in (path, *path.parents):
                if parent != path and parent in checked_directories:
                    break
                if parent.is_symlink():
                    return False
                if parent != path:
                    directory = parent.lstat()
                    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != owner or directory.st_mode & 0o022:
                        return False
                    checked_directories.add(parent)
                if parent == prefix:
                    break
            information = regular(resolved, maximum=MAX_BYTES, owner=owner)
            consumed += information.st_size
            if consumed > MAX_BYTES:
                return False
            if resolved == record:
                if checksum or size:
                    return False
                continue
            if not checksum.startswith("sha256=") or not size.isdigit() or information.st_size != int(size):
                return False
            actual = base64.urlsafe_b64encode(bytes.fromhex(sha256(resolved))).decode().rstrip("=")
            if checksum != "sha256=" + actual:
                return False
        return (
            record in seen
            and executable in seen
            and installation_record(identity, record=record, prefix=prefix) == identity
        )
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, csv.Error, importlib.metadata.PackageNotFoundError):
        return False


def install(source: Path, expected: str) -> dict | None:
    metadata_path = source / "artifact.json"
    if not metadata_path.exists():
        if expected:
            raise ValueError("Expected CLI build input missing")
        return None
    if os.getuid() != 0:
        raise ValueError("CLI preinstallation requires image root")
    if Path(sys.prefix).resolve() != PREFIX:
        raise ValueError("CLI preinstallation requires the isolated prefix")
    metadata = json.loads(metadata_path.read_text())
    if not isinstance(metadata, dict) or set(metadata) != {"filename", "sha256", "version"}:
        raise ValueError("CLI artifact metadata differs")
    if not isinstance(metadata["filename"], str) or Path(metadata["filename"]).name != metadata["filename"]:
        raise ValueError("CLI artifact filename differs")
    wheel = source / metadata["filename"]
    if not wheel.is_file() or wheel.is_symlink():
        raise ValueError("Regular CLI build artifact required")
    if wheel_metadata(wheel) != metadata or metadata["sha256"] != expected:
        raise ValueError("CLI build artifact differs")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--disable-pip-version-check",
            "--no-deps",
            "--no-compile",
            str(wheel),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    identity = installation_record(metadata)
    MARKER.parent.mkdir(parents=True, exist_ok=True)
    MARKER.write_text(json.dumps(identity, sort_keys=True, separators=(",", ":")) + "\n")
    MARKER.chmod(0o444)
    if not verify_installed(expected):
        raise ValueError("Installed CLI identity could not be verified")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "install"))
    parser.add_argument("source", type=Path)
    parser.add_argument("target_or_hash")
    arguments = parser.parse_args()
    result = (
        prepare(arguments.source, Path(arguments.target_or_hash))
        if arguments.operation == "prepare"
        else install(arguments.source, arguments.target_or_hash)
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
