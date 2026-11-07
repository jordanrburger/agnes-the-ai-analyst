import json
import re
import tomllib
from pathlib import Path

import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(2)]

RAILS_BEGIN = "<!-- agnes:begin -->"
DEFAULT_LIMIT = 32768
RAISED_LIMIT = 65536
FILLED_AGENTS_MD_BYTES = (DEFAULT_LIMIT + RAISED_LIMIT) // 2
FILLER_LINE = "filler line for size\n"


def ok(done) -> None:
    assert done.returncode == 0, (done.stdout + done.stderr)[-2000:]


def skill_name(skill_md: Path) -> str:
    match = re.search(r"^name:\s*(\S+)\s*$", skill_md.read_text(encoding="utf-8"), re.MULTILINE)
    return match.group(1) if match else skill_md.parent.name


def served_skills(home: Path) -> list[str]:
    clone = home / ".agnes" / "marketplace"
    try:
        plugins = json.loads((clone / ".claude-plugin" / "marketplace.json").read_text()).get("plugins") or []
    except (OSError, ValueError):
        return []
    names: list[str] = []
    for entry in plugins:
        source = entry.get("source") if isinstance(entry, dict) else None
        if isinstance(source, str):
            names += [skill_name(p) for p in sorted((clone / source).glob("skills/*/SKILL.md"))]
    return sorted(set(names))


@pytest.mark.scenario("2.1")
def test_long_agents_md_is_read_whole(onboarded, evidence):
    driver, ws = onboarded
    agents = ws / "AGENTS.md"
    onboarded_text = agents.read_text()
    filler_lines = max(0, (FILLED_AGENTS_MD_BYTES - len(onboarded_text.encode())) // len(FILLER_LINE))
    agents.write_text(onboarded_text + "\n" + FILLER_LINE * filler_lines + "TAIL-SENTINEL-2-1\n")
    size = len(agents.read_bytes())
    assert DEFAULT_LIMIT < size < RAISED_LIMIT, (
        f"the onboarded AGENTS.md is {len(onboarded_text.encode())} bytes; no filler puts it between the limits"
    )

    ok(driver.agnes("init", "--workspace", str(ws), "--client", "codex", cwd=ws, timeout=600))
    project = tomllib.loads((ws / ".codex" / "config.toml").read_text())
    assert project.get("project_doc_max_bytes") == RAISED_LIMIT

    doctor = driver.agnes("doctor", "--json", cwd=ws)
    ok(doctor)
    rows = json.loads(doctor.stdout)["client"]["clients"]
    budget = [r for r in rows if r.get("client") == "codex" and r.get("capability") == "instruction-budget"]
    evidence(agents_md_bytes=size, budget=budget)
    assert budget and f"of {RAISED_LIMIT}" in budget[0]["detail"], rows

    seen = driver.codex("debug", "prompt-input", cwd=ws).stdout
    assert "TAIL-SENTINEL-2-1" in seen
    assert RAILS_BEGIN in seen


@pytest.mark.scenario("2.2")
def test_agents_override_receives_the_rails(driver, evidence):
    override = driver.home / ".codex" / "AGENTS.override.md"
    override.write_text("# mine\nOVERRIDE-SENTINEL-2-2\n")
    ok(driver.agnes("global", "enable", "--client", "codex", timeout=600))

    text = override.read_text()
    assert text.startswith("# mine\nOVERRIDE-SENTINEL-2-2\n")
    assert RAILS_BEGIN in text
    plain = driver.home / ".codex" / "AGENTS.md"
    assert not plain.exists() or RAILS_BEGIN not in plain.read_text()

    folder = driver.workspace("plain-folder")
    driver.trust(folder)
    seen = driver.codex("debug", "prompt-input", cwd=folder).stdout
    evidence(override_loaded="OVERRIDE-SENTINEL-2-2" in seen, rails_loaded=RAILS_BEGIN in seen)
    assert "OVERRIDE-SENTINEL-2-2" in seen and RAILS_BEGIN in seen


@pytest.mark.scenario("2.3")
@pytest.mark.matrix_row("marketplace-skills-global")
def test_marketplace_skill_loads_inside_and_outside_the_workspace(onboarded, evidence):
    driver, ws = onboarded
    served = served_skills(driver.home)
    if not served:
        pytest.skip("the instance serves analyst_a no marketplace plugin with a skill")
    outside = driver.workspace("plain-folder")
    driver.trust(outside)
    loaded = {}
    for folder in (ws, outside):
        seen = driver.codex("debug", "prompt-input", cwd=folder).stdout
        loaded[str(folder)] = sorted(name for name in served if name in seen)
    evidence(served=served, loaded=loaded)
    assert loaded[str(ws)] == sorted(served), f"served skills missing from the workspace prompt: {loaded}"
    assert loaded[str(outside)] == sorted(served), f"served skills missing outside the workspace: {loaded}"


@pytest.mark.scenario("2.4")
def test_update_keeps_personal_skills_and_instructions(onboarded, evidence):
    driver, ws = onboarded
    personal = driver.home / ".agents" / "skills" / "my-skill"
    personal.mkdir(parents=True)
    (personal / "SKILL.md").write_text("---\nname: my-skill\ndescription: mine\n---\nmine\n")
    codex_skill = driver.home / ".codex" / "skills" / "my-codex-skill"
    codex_skill.mkdir(parents=True)
    (codex_skill / "SKILL.md").write_text("---\nname: my-codex-skill\ndescription: mine\n---\nmine\n")
    rails = driver.home / ".codex" / "AGENTS.md"
    rails.write_text(rails.read_text() + "\nMY-OWN-LINE\n")

    update = driver.agnes("update", "--quiet", cwd=ws, timeout=600)
    evidence(update_tail=(update.stdout + update.stderr)[-800:])
    ok(update)

    assert (personal / "SKILL.md").read_text().startswith("---\nname: my-skill")
    assert (codex_skill / "SKILL.md").is_file()
    text = rails.read_text()
    assert "MY-OWN-LINE" in text
    assert text.count(RAILS_BEGIN) == 1
