import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
COMPOSE_LIB = REPO / "scripts" / "ops" / "agnes-compose-file.sh"
GCP_OVERLAY = REPO / "docker-compose.gcp-logging.yml"
TEMPLATE = REPO / "infra" / "modules" / "customer-instance" / "startup-script.sh.tpl"


def _kai_overlay_text() -> str:
    body = TEMPLATE.read_text()
    start = body.index("<<'KAIYAML'\n") + len("<<'KAIYAML'\n")
    end = body.index("\nKAIYAML\n", start)
    return body[start:end].replace("$${", "${") + "\n"


def _adopt(compose_dir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", "-c", f'. "{COMPOSE_LIB}" && agnes_kai_overlay_adopt_gcp_logging "$1"', "sh", str(compose_dir)],
        capture_output=True,
        check=False,
        text=True,
    )


@pytest.fixture
def compose_dir(tmp_path: Path) -> Path:
    (tmp_path / "docker-compose.kai-agent.yml").write_text(_kai_overlay_text())
    shutil.copy(GCP_OVERLAY, tmp_path / "docker-compose.gcp-logging.yml")
    return tmp_path


def _gcp_logging() -> dict:
    return yaml.safe_load(GCP_OVERLAY.read_text())["services"]["app"]["logging"]


def test_every_engine_service_ships_its_logs_like_the_app(compose_dir: Path):
    result = _adopt(compose_dir)

    assert result.returncode == 0, result.stderr
    services = yaml.safe_load((compose_dir / "docker-compose.kai-agent.yml").read_text())["services"]
    assert set(services) == {"kai-agent", "kai-agent-migrate", "kai-agent-pg"}
    for name, service in services.items():
        assert service.get("logging") == _gcp_logging(), name


def test_the_rest_of_the_overlay_is_unchanged(compose_dir: Path):
    before = yaml.safe_load((compose_dir / "docker-compose.kai-agent.yml").read_text())

    _adopt(compose_dir)

    after = yaml.safe_load((compose_dir / "docker-compose.kai-agent.yml").read_text())
    for service in after["services"].values():
        service.pop("logging")
    assert after == before


def test_running_twice_adds_the_block_once(compose_dir: Path):
    _adopt(compose_dir)
    once = (compose_dir / "docker-compose.kai-agent.yml").read_text()

    assert _adopt(compose_dir).returncode == 0
    assert (compose_dir / "docker-compose.kai-agent.yml").read_text() == once


def test_without_the_cloud_logging_overlay_the_engine_overlay_is_left_alone(compose_dir: Path):
    (compose_dir / "docker-compose.gcp-logging.yml").unlink()
    before = (compose_dir / "docker-compose.kai-agent.yml").read_text()

    assert _adopt(compose_dir).returncode != 0
    assert (compose_dir / "docker-compose.kai-agent.yml").read_text() == before
    assert not (compose_dir / "docker-compose.kai-agent.yml.tmp").exists()


def test_boot_adopts_cloud_logging_only_when_it_is_armed_and_before_the_overlay_joins_the_stack():
    body = TEMPLATE.read_text()
    written = body.index("\nKAIYAML\n")
    adopt = body.index('agnes_kai_overlay_adopt_gcp_logging "$APP_DIR"', written)
    appended = body.index('COMPOSE_FILE_VALUE="$COMPOSE_FILE_VALUE:docker-compose.kai-agent.yml"', written)

    assert adopt < appended
    line_start = body.rindex("\n", 0, adopt)
    previous_line = body[body.rindex("\n", 0, line_start) + 1 : line_start]
    assert previous_line.strip() == 'if agnes_gcp_logging_active "$APP_DIR"; then'


def test_a_tick_that_arms_cloud_logging_late_also_moves_the_engine_before_the_drift_check():
    body = (REPO / "scripts" / "ops" / "agnes-auto-upgrade.sh").read_text()
    armed = body.index('logger -t agnes-auto-upgrade "Cloud Ops Agent is receiving on 127.0.0.1:24224')
    adopt = body.index("agnes_kai_overlay_adopt_gcp_logging /opt/agnes", armed)
    probe_failed = body.index("  else\n", armed)
    drift = body.index("CONFIG_AFTER=$(hash_config_files)", armed)

    assert adopt < probe_failed < drift
