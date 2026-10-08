from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.c4 import file_reader, load_workspace

REPO = Path(__file__).resolve().parents[1]
TOOL = REPO / "scripts" / "c4.py"
DIAGRAMS = REPO / "docs" / "diagrams"
REQUIRED_CODE_ROOTS = {"src", "app", "cli", "connectors", "services", "web"}
APPROVED_CODE_EXCLUDES = {
    "**/tests/**",
    "**/*.test.ts",
    "**/*.test.tsx",
    "**/*.spec.ts",
    "**/*.stories.tsx",
    "web/gates/**",
    "web/.storybook/**",
    "web/playwright.config.ts",
    "web/src/test-setup.ts",
    "web/design-system-baseline.json",
}

TOY_MODEL = """workspace "Toy" "toy" {
    properties {
        "codeRoots" "src"
        "codeExclude" "**/tests/**"
    }
    model {
        sys = softwareSystem "Sys" "the system" {
            app = container "App" "the app" "Python" {
                alpha = component "Alpha" "does alpha" "Python" {
                    properties {
                        "code" "ALPHA_CODE"
                    }
                }
                beta = component "Beta" "does beta" "Python" {
                    properties {
                        "code" "src/b/**"
                    }
                }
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


def write(repo: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def toy_model(alpha_code: str = "src/a.py", relationships: str = 'alpha -> beta "calls" "in-process"') -> str:
    return TOY_MODEL.replace("ALPHA_CODE", alpha_code).replace("RELATIONSHIPS", relationships)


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
    write(
        repo,
        {
            "docs/c4/workspace.dsl": toy_model(),
            "src/a.py": "A = 1\n",
            "src/b/x.py": "X = 1\n",
            "src/b/y.py": "Y = 1\n",
            "src/tests/test_a.py": "def test_a():\n    pass\n",
        },
    )
    generated = run_c4(repo, "generate")
    assert generated.returncode == 0, generated.stdout + generated.stderr
    commit_all(repo, "toy model")
    return repo


def rewrite_model(repo: Path, model: str) -> None:
    write(repo, {"docs/c4/workspace.dsl": model})
    generated = run_c4(repo, "generate")
    assert generated.returncode == 0, generated.stdout + generated.stderr


def assert_check_fails(repo: Path, *needles: str) -> None:
    result = run_c4(repo, "check")
    assert result.returncode == 1, f"check passed but should have failed:\n{result.stdout}{result.stderr}"
    for needle in needles:
        assert needle in result.stdout, f"{needle!r} missing from:\n{result.stdout}"


def test_the_repository_model_is_clean() -> None:
    result = run_c4(REPO, "check")
    assert result.returncode == 0, f"scripts/c4.py check failed:\n{result.stdout}{result.stderr}"


def test_the_coverage_perimeter_is_not_weakened() -> None:
    workspace = load_workspace("docs/c4/workspace.dsl", file_reader(REPO))
    roots = set(workspace.properties.get("codeRoots", "").split())
    excludes = set(workspace.properties.get("codeExclude", "").split())
    assert REQUIRED_CODE_ROOTS <= roots, f"codeRoots lost {sorted(REQUIRED_CODE_ROOTS - roots)}"
    assert excludes <= APPROVED_CODE_EXCLUDES, (
        f"codeExclude gained {sorted(excludes - APPROVED_CODE_EXCLUDES)}; only tests and test tooling may be excluded"
    )


def test_where_names_the_owner_of_a_real_file() -> None:
    result = run_c4(REPO, "where", "src/orchestrator.py")
    assert result.returncode == 0, result.stderr
    assert "wkOrchestrator" in result.stdout


def test_the_toy_model_is_clean(toy: Path) -> None:
    result = run_c4(toy, "check")
    assert result.returncode == 0, result.stdout


def test_an_untracked_file_no_element_owns_fails(toy: Path) -> None:
    write(toy, {"src/c.py": "C = 1\n"})
    assert_check_fails(toy, "src/c.py: no element owns this file")


def test_a_file_deleted_from_the_working_tree_is_not_demanded(toy: Path) -> None:
    (toy / "src" / "b" / "y.py").unlink()
    result = run_c4(toy, "check")
    assert result.returncode == 0, result.stdout


def test_the_most_specific_glob_wins(toy: Path) -> None:
    rewrite_model(toy, toy_model(alpha_code="src/a.py src/b/x.py"))
    result = run_c4(toy, "check")
    assert result.returncode == 0, result.stdout
    assert "alpha" in run_c4(toy, "where", "src/b/x.py").stdout


def test_equally_specific_globs_of_two_elements_fail(toy: Path) -> None:
    rewrite_model(toy, toy_model(alpha_code="src/a.py src/b/**"))
    assert_check_fails(toy, "src/b/x.py: equally specific globs")


def test_a_glob_that_owns_nothing_fails(toy: Path) -> None:
    rewrite_model(toy, toy_model(alpha_code="src/a.py src/missing/**"))
    assert_check_fails(toy, "glob 'src/missing/**' of 'alpha' owns no file")


def test_a_dead_glob_outside_the_coverage_roots_fails(toy: Path) -> None:
    rewrite_model(toy, toy_model(alpha_code="src/a.py docs/nothing.md"))
    assert_check_fails(toy, "glob 'docs/nothing.md' of 'alpha' owns no file")


def test_a_component_without_code_fails(toy: Path) -> None:
    write(toy, {"docs/c4/workspace.dsl": toy_model().replace('"code" "src/b/**"', '"owner" "nobody"')})
    assert_check_fails(toy, "component 'beta' has no \"code\" property")


def test_a_container_with_components_cannot_own_code(toy: Path) -> None:
    model = toy_model().replace(
        'app = container "App" "the app" "Python" {\n',
        'app = container "App" "the app" "Python" {\n                properties {\n                    "code" "src/a.py"\n                }\n',
    )
    write(toy, {"docs/c4/workspace.dsl": model})
    assert_check_fails(toy, "container 'app' has components, so its code belongs to them")


def test_an_invalid_identifier_fails(toy: Path) -> None:
    write(toy, {"docs/c4/workspace.dsl": toy_model().replace("beta = component", "bad.id = component")})
    result = run_c4(toy, "check")
    assert result.returncode == 1
    assert "'bad.id' is not a valid identifier" in result.stdout


def test_a_dangling_reference_fails(toy: Path) -> None:
    write(toy, {"docs/c4/workspace.dsl": toy_model(relationships='alpha -> ghost "goes nowhere"')})
    assert_check_fails(toy, "undefined element 'ghost'")


def test_a_stale_generated_file_fails(toy: Path) -> None:
    write(toy, {"docs/c4/workspace.dsl": toy_model().replace('"Alpha"', '"Alpha renamed"')})
    assert_check_fails(toy, "docs/c4/CODEMAP.md: out of date", "docs/c4/DIAGRAMS.md: out of date")


def test_generate_is_deterministic(toy: Path) -> None:
    before = {name: (toy / "docs" / "c4" / name).read_bytes() for name in ("CODEMAP.md", "DIAGRAMS.md")}
    assert run_c4(toy, "generate").returncode == 0
    after = {name: (toy / "docs" / "c4" / name).read_bytes() for name in ("CODEMAP.md", "DIAGRAMS.md")}
    assert before == after


def test_diff_reports_an_added_component_and_relationship(toy: Path) -> None:
    base_model = toy_model(relationships="").replace(
        """                beta = component "Beta" "does beta" "Python" {
                    properties {
                        "code" "src/b/**"
                    }
                }
""",
        "",
    )
    write(toy, {"docs/c4/workspace.dsl": base_model.replace('"code" "src/a.py"', '"note" "no code yet"')})
    base = commit_all(toy, "base without beta and without code")
    rewrite_model(toy, toy_model())
    head = commit_all(toy, "add beta")
    result = run_c4(toy, "diff", "--base", base, "--head", head)
    assert result.returncode == 0, result.stderr
    assert "### Added elements" in result.stdout
    assert "`beta` component **Beta**" in result.stdout
    assert "`alpha` → `beta`: calls [in-process]" in result.stdout
    assert "code: +`src/a.py`" in result.stdout


def test_diff_against_a_base_without_a_model_lists_every_element(toy: Path) -> None:
    root = git(toy, "rev-list", "--max-parents=0", "HEAD")
    git(toy, "checkout", "-q", "--orphan", "bare")
    git(toy, "rm", "-rq", "--cached", ".")
    write(toy, {"README.md": "no model\n"})
    git(toy, "add", "README.md")
    git(toy, "commit", "-q", "-m", "no model")
    bare = git(toy, "rev-parse", "HEAD")
    result = run_c4(toy, "diff", "--base", bare, "--head", root)
    assert result.returncode == 0, result.stderr
    for element in ("`sys`", "`app`", "`alpha`", "`beta`"):
        assert element in result.stdout


def with_component(model: str, identifier: str) -> str:
    end_of_beta = """                        "code" "src/b/**"
                    }
                }
"""
    component = f"""                {identifier} = component "{identifier.title()}" "does {identifier}" "Python" {{
                    properties {{
                        "code" "src/{identifier}.py"
                    }}
                }}
"""
    return model.replace(end_of_beta, end_of_beta + component)


def test_a_dangling_symlink_no_element_owns_fails(toy: Path) -> None:
    (toy / "src" / "link.py").symlink_to("missing-target.py")
    assert_check_fails(toy, "src/link.py: no element owns this file")


def test_equally_specific_globs_outside_the_roots_fail(toy: Path) -> None:
    write(toy, {"notes/x.md": "x\n"})
    model = toy_model(alpha_code="src/a.py notes/**").replace('"code" "src/b/**"', '"code" "src/b/** notes/**"')
    rewrite_model(toy, model)
    assert_check_fails(toy, "notes/x.md: equally specific globs")


def test_where_normalizes_a_relative_path_and_refuses_an_escape(toy: Path) -> None:
    assert "alpha" in run_c4(toy, "where", "./src/a.py").stdout
    assert "outside the repository" in run_c4(toy, "where", "src/b/../../../outside.py").stdout


def test_diff_with_an_explicit_head_uses_the_merge_base_of_that_head(toy: Path) -> None:
    git(toy, "checkout", "-q", "-b", "feature")
    rewrite_model(toy, with_component(toy_model(), "gamma"))
    write(toy, {"src/gamma.py": "G = 1\n"})
    commit_all(toy, "feature adds gamma")
    git(toy, "checkout", "-q", "main")
    rewrite_model(toy, with_component(toy_model(), "delta"))
    write(toy, {"src/delta.py": "D = 1\n"})
    commit_all(toy, "main adds delta")
    result = run_c4(toy, "diff", "--base", "main", "--head", "feature")
    assert result.returncode == 0, result.stderr
    assert "`gamma`" in result.stdout
    assert "`delta`" not in result.stdout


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
