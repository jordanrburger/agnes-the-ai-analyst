from __future__ import annotations

import re
import subprocess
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
READER_AWK = re.compile(r"awk -v quote=\"'\" '[^\n]*?print line; exit \}'")


def _backend(tmp_path: Path, text: str) -> str:
    instance_yaml = tmp_path / "instance.yaml"
    instance_yaml.write_text(text)
    result = subprocess.run(
        ["sh", "-c", f'. "{COMPOSE_LIB}"; agnes_database_backend "$1"', "sh", str(instance_yaml)],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


@pytest.mark.parametrize(
    "text",
    [
        "artifacts:\n  object_store:\n    backend: gcs\ndatabase:\n  backend: side_car\n",
        "database:\n  backend: side_car\nartifacts:\n  object_store:\n    backend: local\n",
        'coordination:\n  backend: redis\ndatabase:\n  url: postgresql://x\n  backend: "side_car"\n',
        "database:\n  backend: side_car # app state\n",
        "database:  # managed by the state applier\n  options:\n    backend: duckdb\n  backend: 'side_car'\n",
        "database:\n\n    # four-space indent\n    backend: side_car\n",
    ],
)
def test_the_database_backend_is_read_from_the_database_section_only(tmp_path, text):
    assert _backend(tmp_path, text) == "side_car"


def test_no_database_section_reads_as_no_backend(tmp_path):
    assert _backend(tmp_path, "artifacts:\n  object_store:\n    backend: s3\n") == ""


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
    )
    assert "docker-compose.postgres.yml" in result.stdout.split(":")


@pytest.mark.parametrize("reader", READERS, ids=lambda p: p.name)
def test_no_reader_takes_the_first_backend_line_of_the_file(reader):
    text = reader.read_text()
    assert not FIRST_BACKEND_LINE.search(text), f"{reader.name} reads the first backend: line of instance.yaml"
    assert READER_AWK.search(text) or "agnes_database_backend" in text, reader.name


def test_every_copy_of_the_reader_is_the_one_the_tests_exercise():
    canonical = READER_AWK.search(COMPOSE_LIB.read_text()).group(0)
    for reader in READERS:
        for copy in READER_AWK.findall(reader.read_text()):
            assert copy == canonical, f"{reader.name} carries a different database.backend reader"
