from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
COMPOSE_LIB = REPO / "scripts" / "ops" / "agnes-compose-file.sh"
READERS = (
    REPO / "scripts" / "ops" / "agnes-compose-file.sh",
    REPO / "scripts" / "ops" / "post-deploy-smoke-test.sh",
    REPO / "infra" / "modules" / "customer-instance" / "startup-script.sh.tpl",
    REPO / "infra" / "modules" / "customer-instance" / "files" / "agnes-db-backup.sh",
)
FIRST_BACKEND_LINE = re.compile(r"sed -n 's/\^\[\[:space:\]\]\*backend:")
READER_FUNCTION = re.compile(r"^agnes_database_backend\(\) \{\n.*?^\}\n", re.MULTILINE | re.DOTALL)

BLOCK_STYLE = [
    "artifacts:\n  object_store:\n    backend: gcs\ndatabase:\n  backend: side_car\n",
    "database:\n  backend: side_car\nartifacts:\n  object_store:\n    backend: local\n",
    'coordination:\n  backend: redis\ndatabase:\n  url: postgresql://x\n  backend: "side_car"\n',
    "database:\n  backend: side_car # app state\n",
    "database:  # managed by the state applier\n  options:\n    backend: duckdb\n  backend: 'side_car'\n",
    "database:\n\n    # four-space indent\n    backend: side_car\n",
]
YAML_ONLY = [
    "database: {backend: side_car}\n",
    '"database":\n  "backend": side_car\n',
    "artifacts: {object_store: {backend: gcs}}\ndatabase: {url: 'postgresql://x', backend: side_car}\n",
]


def _env(tmp_path: Path, *, without_yaml: bool) -> dict[str, str]:
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"}
    if without_yaml:
        stub = tmp_path / "no_yaml"
        stub.mkdir(exist_ok=True)
        (stub / "yaml.py").write_text("raise ImportError('no PyYAML on this host')\n")
        env["PYTHONPATH"] = str(stub)
    return env


def _backend(tmp_path: Path, text: str, *, without_yaml: bool = False) -> str:
    instance_yaml = tmp_path / "instance.yaml"
    instance_yaml.write_text(text)
    result = subprocess.run(
        ["sh", "-c", f'. "{COMPOSE_LIB}"; agnes_database_backend "$1"', "sh", str(instance_yaml)],
        capture_output=True,
        text=True,
        check=True,
        env=_env(tmp_path, without_yaml=without_yaml),
    )
    return result.stdout.strip()


@pytest.mark.parametrize("text", BLOCK_STYLE + YAML_ONLY)
def test_the_database_backend_is_read_from_the_database_section_only(tmp_path, text):
    assert _backend(tmp_path, text) == "side_car"


@pytest.mark.parametrize("text", BLOCK_STYLE)
def test_without_pyyaml_the_fallback_reads_block_style_the_same_way(tmp_path, text):
    assert _backend(tmp_path, text, without_yaml=True) == "side_car"


def test_no_database_section_reads_as_no_backend(tmp_path):
    assert _backend(tmp_path, "artifacts:\n  object_store:\n    backend: s3\n") == ""


def test_malformed_yaml_reads_as_no_backend_like_the_application(tmp_path):
    assert _backend(tmp_path, "database:\n  backend: side_car\n  url: [unclosed\n") == ""


def test_the_resolver_engages_the_side_car_when_artifacts_sort_first(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "instance.yaml").write_text(
        "artifacts:\n  object_store:\n    backend: gcs\ndatabase:\n  backend: side_car\n"
    )
    result = subprocess.run(
        ["sh", "-c", f'. "{COMPOSE_LIB}"; agnes_resolve_compose_file "$1" "$2"', "sh", str(tmp_path), str(state)],
        capture_output=True,
        text=True,
        check=True,
        env=_env(tmp_path, without_yaml=False),
    )
    assert "docker-compose.postgres.yml" in result.stdout.split(":")


@pytest.mark.parametrize("reader", READERS, ids=lambda p: p.name)
def test_no_reader_takes_the_first_backend_line_of_the_file(reader):
    text = reader.read_text()
    assert not FIRST_BACKEND_LINE.search(text), f"{reader.name} reads the first backend: line of instance.yaml"
    assert "agnes_database_backend" in text, reader.name


def test_every_copy_of_the_reader_is_the_one_the_tests_exercise():
    canonical = READER_FUNCTION.search(COMPOSE_LIB.read_text()).group(0)
    for reader in READERS:
        for copy in READER_FUNCTION.findall(reader.read_text()):
            assert copy == canonical, f"{reader.name} carries a different database.backend reader"
