"""Skills command — agnes skills. Knowledge base for AI agents."""

import json
from pathlib import Path

import typer

skills_app = typer.Typer(help="Built-in knowledge base for AI agents")

SKILLS_DIR = Path(__file__).parent.parent / "skills"


def _extract_description(text: str) -> str:
    """Return a one-line description for a skill's markdown source.

    Skills that open with a YAML frontmatter block (``---`` / ``key: value``
    pairs / ``---``) use its ``description:`` field. Everything else falls
    back to the first non-empty heading or text line, as before — this used
    to just be "the first line", which returned the bare ``---`` fence for
    any file with frontmatter.
    """
    lines = text.split("\n")
    body_lines = lines
    if lines and lines[0].strip() == "---":
        frontmatter_lines: list[str] = []
        body_lines = []
        for i, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                body_lines = lines[i + 1 :]
                break
            frontmatter_lines.append(line)
        for line in frontmatter_lines:
            if line.strip().startswith("description:"):
                return line.split(":", 1)[1].strip().strip("\"'")
    for line in body_lines:
        stripped = line.strip("# ").strip()
        if stripped:
            return stripped
    return ""


@skills_app.command("list")
def list_skills(as_json: bool = typer.Option(False, "--json", help="Output as JSON")):
    """List available skills."""
    if not SKILLS_DIR.exists():
        if as_json:
            typer.echo(json.dumps([]))
            return
        typer.echo("No skills directory found.")
        return
    rows = []
    for f in sorted(SKILLS_DIR.glob("*.md")):
        name = f.stem
        description = _extract_description(f.read_text(encoding="utf-8"))
        rows.append({"name": name, "description": description})
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    for row in rows:
        typer.echo(f"  {row['name']:25s} {row['description']}")


@skills_app.command("show")
def show_skill(name: str = typer.Argument(..., help="Skill name to display")):
    """Display a skill's content."""
    skill_file = SKILLS_DIR / f"{name}.md"
    if not skill_file.exists():
        typer.echo(f"Skill '{name}' not found. Run: agnes skills list", err=True)
        raise typer.Exit(1)
    typer.echo(skill_file.read_text(encoding="utf-8"))
