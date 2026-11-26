import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = ROOT / "app/initial_workspace_default/docker-sandbox/Dockerfile"
REQUIREMENTS = ROOT / "app/computer/runner-requirements.txt"


def _sandbox_pins() -> list[str]:
    lines = DOCKERFILE.read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("RUN pip install"))
    block = [lines[start]]
    while block[-1].rstrip().endswith("\\"):
        start += 1
        block.append(lines[start])
    return re.findall(r'"([^"]+)"', "\n".join(block))


def test_runner_requirements_match_sandbox_dockerfile():
    pins = _sandbox_pins()
    assert pins
    requirements = [line.strip() for line in REQUIREMENTS.read_text().splitlines() if line.strip()]
    assert set(requirements) == set(pins)
    assert len(requirements) == len(set(requirements))


def test_cloud_init_embeds_the_shipped_files():
    import yaml

    computer = ROOT / "app/computer"
    config = yaml.safe_load((computer / "cloud-init.yaml").read_text())
    embedded = {
        str(Path(item["path"]).relative_to("/opt/agnes-computer")): item["content"] for item in config["write_files"]
    }
    assert embedded
    for name, content in embedded.items():
        assert content == (computer / name).read_text(), name
    assert {
        "provision.sh",
        "desktop.sh",
        "computer-agent.py",
        "owner-browser.py",
        "launch.sh",
        "wallpaper.py",
        "tint2rc",
        "runner-requirements.txt",
        "vault-extension/manifest.json",
        "vault-extension/background.js",
        "vault-extension/content.js",
        "vault-extension/recorder.js",
        "vault-extension/store.js",
    } <= set(embedded)
    assert len(embedded) == len(config["write_files"])
    assert config["runcmd"] == [["bash", "/opt/agnes-computer/provision.sh"]]
