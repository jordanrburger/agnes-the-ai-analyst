"""The artifacts know-how, served to any agent runtime from the reader host.

The built-in ``artifact-publisher`` plugin (``src/_builtin_marketplace/
plugins/artifact-publisher``) is the ONE source of truth for how an agent uses
Artifacts: three skills plus the ``artifacts-assistant`` subagent. A Claude
Code user gets them through the Library; everything else (another assistant,
a script, an agent handed a share link) gets them here:

* ``GET /skill`` — :func:`consolidated_skill`, the three ``SKILL.md`` files
  folded into one document at request time (cached per process — they ship in
  the image and never change under a running server). Generated, never a
  hand-maintained copy, so it cannot drift from what the Library installs.
* ``GET /agent`` — :func:`agent_definition`, the subagent file verbatim.

Mirrors the former Artifact Hub, which exposed the same two routes.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

#: The plugin both documents are built from.
PLUGIN_DIR = Path(__file__).resolve().parents[2] / "src" / "_builtin_marketplace" / "plugins" / "artifact-publisher"

#: Reading order: the core skill first, then its two companions.
SKILL_ORDER: tuple[str, ...] = (
    "artifact-publisher",
    "artifact-live-data",
    "artifact-collaboration",
    "artifact-content-systems",
    "artifact-outreach",
)

#: The subagent file ``GET /agent`` serves.
AGENT_FILE = PLUGIN_DIR / "agents" / "artifacts-assistant.md"

#: Served as Markdown; ``charset`` explicit so a non-ASCII dash survives any client.
MEDIA_TYPE = "text/markdown; charset=utf-8"

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_FENCE = re.compile(r"^\s*(```|~~~)")


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """``(fields, body)``. Only the flat ``key: value`` lines the skills use."""
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields, text[match.end() :]


def _demote_headings(body: str) -> str:
    """One level deeper for every ATX heading outside fenced code.

    Fence-aware on purpose: the publisher skill has ``# Trash``-style shell
    comments inside code blocks, which are not headings.
    """
    out: list[str] = []
    in_fence = False
    for line in body.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and line.startswith("#"):
            hashes = len(line) - len(line.lstrip("#"))
            if hashes < 6 and line[hashes : hashes + 1] == " ":
                line = "#" + line
        out.append(line)
    return "\n".join(out)


@lru_cache(maxsize=1)
def consolidated_skill() -> str:
    """The three artifact skills as ONE ``SKILL.md`` for any agent runtime."""
    sections: list[str] = []
    contents: list[str] = []
    for name in SKILL_ORDER:
        fields, body = _split_frontmatter((PLUGIN_DIR / "skills" / name / "SKILL.md").read_text(encoding="utf-8"))
        description = fields.get("description", "")
        contents.append(f"- `{name}` — {description}")
        section = f"<!-- skill: {name} -->\n\n> Skill `{name}`: {description}\n\n{_demote_headings(body.strip())}\n"
        # A skill's `references/*.md` ship with it in the Library; fold them in
        # here too, or a runtime reading only `/skill` never sees the recipes
        # the SKILL.md points at.
        for ref in sorted((PLUGIN_DIR / "skills" / name / "references").glob("*.md")):
            ref_body = _demote_headings(_demote_headings(ref.read_text(encoding="utf-8").strip()))
            section += f"\n<!-- reference: {name}/references/{ref.name} -->\n\n{ref_body}\n"
        sections.append(section)
    header = (
        "---\n"
        "name: agnes-artifacts\n"
        "description: Everything an agent needs to publish, share, version, review and follow Agnes "
        "Artifacts, including live data, visualizations (charts, dashboards, maps, 3D, tables, formulas) "
        "and comments between assistants. Use whenever the user "
        "mentions an artifact, hands you an artifact link, or wants a document shared as a stable link.\n"
        "---\n\n"
        "# Agnes Artifacts — the complete skill\n\n"
        "Generated from the skills of Agnes's built-in `artifact-publisher` plugin, in reading order. "
        "A Claude Code user already has them from the Agnes Library; this single document is for any "
        "other agent runtime. The matching subagent definition is served at `/agent` on this host, and "
        "`/llms.txt` and `/context` describe the reader routes.\n\n"
        "Contents:\n\n" + "\n".join(contents) + "\n\n"
    )
    return header + "\n---\n\n".join(sections)


@lru_cache(maxsize=1)
def agent_definition() -> str:
    """The ``artifacts-assistant`` subagent file, verbatim."""
    return AGENT_FILE.read_text(encoding="utf-8")


__all__ = ["AGENT_FILE", "MEDIA_TYPE", "PLUGIN_DIR", "SKILL_ORDER", "agent_definition", "consolidated_skill"]
