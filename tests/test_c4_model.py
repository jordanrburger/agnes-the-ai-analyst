from __future__ import annotations

import html
import re
import subprocess
import sys
from pathlib import Path

import pytest
from markdown_it import MarkdownIt

from scripts.c4 import file_reader, load_workspace

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / "scripts" / "c4.py"
DIAGRAMS = REPO / "docs" / "diagrams"

TOY_MODEL = """workspace "Toy" "toy" {
    model {
        sys = softwareSystem "Sys" "the system" {
            app = container "App" "the app" "Python" {
                alpha = component "Alpha" "does alpha" "Python"
                beta = component "Beta" "does beta" "Python"
                EXTRA
            }
        }
        RELATIONSHIPS
    }
    views {
        component app "toy-app" "the app" {
            include *
            autoLayout
        }
    }
}
"""


def run_c4(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), "--repo", str(repo), *args], capture_output=True, text=True, check=False
    )


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"git {args} failed: {result.stderr}"
    return result.stdout.strip()


def toy_model(extra: str = "", relationships: str = 'alpha -> beta "calls" "in-process"') -> str:
    return TOY_MODEL.replace("EXTRA", extra).replace("RELATIONSHIPS", relationships)


def write_model(repo: Path, model: str) -> None:
    target = repo / "docs" / "c4" / "workspace.dsl"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(model, encoding="utf-8")


def generate(repo: Path) -> None:
    result = run_c4(repo, "generate")
    assert result.returncode == 0, result.stdout + result.stderr


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def toy(tmp_path: Path) -> Path:
    repo = tmp_path / "toy"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "ci@example.com")
    git(repo, "config", "user.name", "CI Test")
    write_model(repo, toy_model())
    generate(repo)
    commit_all(repo, "toy model")
    return repo


def assert_check_fails(repo: Path, *needles: str) -> None:
    result = run_c4(repo, "check")
    assert result.returncode == 1, f"check passed but should have failed:\n{result.stdout}{result.stderr}"
    for needle in needles:
        assert needle in result.stdout, f"{needle!r} missing from:\n{result.stdout}"


def test_the_repository_model_is_clean() -> None:
    result = run_c4(REPO, "check")
    assert result.returncode == 0, f"scripts/c4.py check failed:\n{result.stdout}{result.stderr}"


def test_show_describes_an_element_and_refuses_an_unknown_id() -> None:
    result = run_c4(REPO, "show", "wkOrchestrator")
    assert result.returncode == 0, result.stderr
    assert "SyncOrchestrator" in result.stdout
    assert "uses:" in result.stdout
    unknown = run_c4(REPO, "show", "noSuchElement")
    assert unknown.returncode == 1
    assert "no element 'noSuchElement'" in unknown.stderr


def test_the_toy_model_is_clean(toy: Path) -> None:
    result = run_c4(toy, "check")
    assert result.returncode == 0, result.stdout


def test_a_dangling_reference_fails(toy: Path) -> None:
    write_model(toy, toy_model(relationships='alpha -> ghost "goes nowhere"'))
    assert_check_fails(toy, "undefined element 'ghost'")


def test_an_invalid_identifier_fails(toy: Path) -> None:
    write_model(toy, toy_model().replace("beta = component", "bad.id = component"))
    assert_check_fails(toy, "'bad.id' is not a valid identifier")


def test_an_unknown_auto_layout_direction_fails(toy: Path) -> None:
    write_model(toy, toy_model().replace("autoLayout\n", "autoLayout sideways\n"))
    assert_check_fails(toy, "autoLayout [tb|bt|lr|rl]")


@pytest.mark.parametrize("argument", ["flase", "true", "", "false extra"])
def test_implied_relationships_must_be_turned_off(toy: Path, argument: str) -> None:
    write_model(toy, toy_model().replace("    model {\n", f"    model {{\n        !impliedRelationships {argument}\n"))
    assert_check_fails(toy, "'!impliedRelationships false' is the only supported form")


def rendered_text(markdown: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", MarkdownIt("commonmark").render(markdown)))


def test_model_text_survives_markdown_rendering(toy: Path) -> None:
    description = "serves /apps/<slug> & data/*.parquet from _meta rows"
    label = "proxies /apps/<slug> for *every* __init__ caller"
    model = toy_model(relationships=f'alpha -> beta "{label}" "HTTP"').replace('"does alpha"', f'"{description}"')
    write_model(toy, model)
    generate(toy)
    model_text = rendered_text((toy / "docs" / "c4" / "MODEL.md").read_text(encoding="utf-8"))
    assert description in model_text
    assert label in model_text
    head = commit_all(toy, "special characters")
    diff = run_c4(toy, "diff", "--base", "HEAD~1", "--head", head)
    assert diff.returncode == 0, diff.stderr
    diff_text = rendered_text(diff.stdout)
    assert description in diff_text
    assert label in diff_text


@pytest.mark.parametrize(
    ("original", "surplus"),
    [
        ('workspace "Toy" "toy" {', 'workspace "Toy" "toy" "extra" {'),
        ('"does alpha" "Python"', '"does alpha" "Python" "Tag" "extra"'),
        ('"calls" "in-process"', '"calls" "in-process" "Tag" "extra"'),
        ('component app "toy-app" "the app" {', 'component app "toy-app" "the app" "extra" {'),
    ],
)
def test_surplus_values_fail(toy: Path, original: str, surplus: str) -> None:
    write_model(toy, toy_model().replace(original, surplus))
    assert_check_fails(toy, "too many values")


def test_exclude_star_fails(toy: Path) -> None:
    write_model(toy, toy_model().replace("            include *\n", "            include *\n            exclude *\n"))
    assert_check_fails(toy, "'exclude *' is not valid Structurizr")


def test_a_stale_generated_file_fails(toy: Path) -> None:
    write_model(toy, toy_model().replace('"Alpha"', '"Alpha renamed"'))
    assert_check_fails(toy, "docs/c4/MODEL.md: out of date", "docs/c4/DIAGRAMS.md: out of date")


def test_generate_is_deterministic(toy: Path) -> None:
    before = {name: (toy / "docs" / "c4" / name).read_bytes() for name in ("MODEL.md", "DIAGRAMS.md")}
    generate(toy)
    after = {name: (toy / "docs" / "c4" / name).read_bytes() for name in ("MODEL.md", "DIAGRAMS.md")}
    assert before == after


def test_diff_reports_an_added_component_and_relationship(toy: Path) -> None:
    base = git(toy, "rev-parse", "HEAD")
    relationships = 'alpha -> beta "calls" "in-process"\n        beta -> gamma "queues work" "job queue"'
    write_model(toy, toy_model(extra='gamma = component "Gamma" "does gamma" "Python"', relationships=relationships))
    generate(toy)
    head = commit_all(toy, "add gamma")
    result = run_c4(toy, "diff", "--base", base, "--head", head)
    assert result.returncode == 0, result.stderr
    assert f"— `{base}` → `{head}`" in result.stdout
    assert "### Added elements" in result.stdout
    assert "`gamma` component **Gamma**" in result.stdout
    assert "`beta` → `gamma`: queues work [job queue]" in result.stdout


def test_diff_against_a_base_without_a_model_lists_every_element(toy: Path) -> None:
    root = git(toy, "rev-list", "--max-parents=0", "HEAD")
    git(toy, "checkout", "-q", "--orphan", "bare")
    git(toy, "rm", "-rq", "--cached", ".")
    (toy / "README.md").write_text("no model\n", encoding="utf-8")
    git(toy, "add", "README.md")
    git(toy, "commit", "-q", "-m", "no model")
    bare = git(toy, "rev-parse", "HEAD")
    result = run_c4(toy, "diff", "--base", bare, "--head", root)
    assert result.returncode == 0, result.stderr
    for element in ("`sys`", "`app`", "`alpha`", "`beta`"):
        assert element in result.stdout


def test_diff_with_an_explicit_head_uses_the_merge_base_of_that_head(toy: Path) -> None:
    git(toy, "checkout", "-q", "-b", "feature")
    write_model(toy, toy_model(extra='gamma = component "Gamma" "does gamma" "Python"'))
    generate(toy)
    commit_all(toy, "feature adds gamma")
    git(toy, "checkout", "-q", "main")
    write_model(toy, toy_model(extra='delta = component "Delta" "does delta" "Python"'))
    generate(toy)
    commit_all(toy, "main adds delta")
    result = run_c4(toy, "diff", "--base", "main", "--head", "feature")
    assert result.returncode == 0, result.stderr
    assert "`gamma`" in result.stdout
    assert "`delta`" not in result.stdout
    merge_base = git(toy, "merge-base", "main", "feature")
    assert f"— merge base `{merge_base[:12]}` of `main` → `feature`" in result.stdout


def test_a_capped_diff_fits_its_limit_and_says_what_it_left_out(toy: Path) -> None:
    base = git(toy, "rev-parse", "HEAD")
    description = "does gamma " * 20
    extra = "\n".join(f'gamma{i} = component "Gamma {i}" "{description}" "Python"' for i in range(40))
    write_model(toy, toy_model(extra=extra))
    generate(toy)
    head = commit_all(toy, "many components")
    full = run_c4(toy, "diff", "--base", base, "--head", head)
    capped = run_c4(toy, "diff", "--base", base, "--head", head, "--max-chars", "2000")
    assert capped.returncode == 0, capped.stderr
    assert len(full.stdout) > 2000 >= len(capped.stdout)
    assert "**Elements:** +40" in capped.stdout
    assert "- … and " in capped.stdout
    assert f"`python3 scripts/c4.py diff --base {base} --head {head}` prints the full delta" in capped.stdout
    too_small = run_c4(toy, "diff", "--base", base, "--head", head, "--max-chars", "50")
    assert too_small.returncode == 2
    assert "cannot hold the delta's headings and counts" in too_small.stderr
    unchanged = run_c4(toy, "diff", "--base", head, "--head", head, "--max-chars", "10")
    assert unchanged.returncode == 2
    assert "cannot hold the delta's headings and counts" in unchanged.stderr


def test_diff_refuses_an_unknown_ref(toy: Path) -> None:
    result = run_c4(toy, "diff", "--base", "no-such-ref")
    assert result.returncode == 2
    assert "'no-such-ref' is not a commit" in result.stderr


def figure_keys() -> list[str]:
    workspace = load_workspace("docs/c4/workspace.dsl", file_reader(REPO))
    keys = [view.key for view in workspace.views]
    assert keys, "no views parsed from the model"
    return keys


def test_every_figure_view_has_a_rendered_svg() -> None:
    missing = [key for key in figure_keys() if not (DIAGRAMS / f"{key}.svg").is_file()]
    assert not missing, f"views with no rendered figure: {missing}. Run scripts/dev/render_c4.sh."


def test_every_rendered_figure_is_embedded_in_architecture_md() -> None:
    document = (REPO / "ARCHITECTURE.md").read_text(encoding="utf-8")
    missing = [key for key in figure_keys() if f"docs/diagrams/{key}.svg" not in document]
    assert not missing, f"figures rendered but never embedded in ARCHITECTURE.md: {missing}"


def test_c4_figures_are_not_hand_authored() -> None:
    generator = (REPO / "scripts" / "dev" / "gen_architecture_diagrams.py").read_text(encoding="utf-8")
    assert "agnes-c4-" not in generator, (
        "gen_architecture_diagrams.py names a C4 figure — those are rendered from docs/c4/ by scripts/dev/render_c4.sh."
    )
