import pytest

from app.chat.profiles import ChatProfile, get_profile

ALL_SLUGS = [
    "data-package-builder",
    "mcp-connect",
    "marketplace-author",
    "corporate-memory",
    "skill-author",
    "agent-author",
]


def test_known_profile_resolves():
    p = get_profile("data-package-builder")
    assert isinstance(p, ChatProfile)
    assert p.slug == "data-package-builder"
    assert "data package" in p.claude_md.lower()
    assert p.skill_name and p.skill_body
    # persona must steer the agent at the existing admin endpoints
    assert "/api/admin/data-packages" in p.skill_body


def test_skill_author_profile_registered():
    p = get_profile("skill-author")
    assert p is not None
    assert p.skill_name == "agnes-skill-authoring"
    assert "use when" in p.claude_md.lower()  # trigger-quality rule is in the persona
    assert p.skill_body.startswith("---\n")
    assert "/api/store/entities/from-markdown" in p.skill_body


def test_agent_author_profile_registered():
    p = get_profile("agent-author")
    assert p is not None
    assert p.skill_name == "agnes-agent-authoring"
    assert "use when" in p.claude_md.lower()  # trigger-quality rule is in the persona
    assert p.skill_body.startswith("---\n")
    assert "/api/store/entities/from-markdown" in p.skill_body
    assert "type" in p.skill_body.lower() and "agent" in p.skill_body.lower()


@pytest.mark.parametrize("slug", ALL_SLUGS)
def test_every_profile_is_well_formed(slug):
    p = get_profile(slug)
    assert isinstance(p, ChatProfile)
    assert p.slug == slug
    assert p.claude_md.strip()
    # skill body must be a valid SKILL.md (frontmatter with name + description)
    assert p.skill_body.startswith("---\n")
    assert f"name: {p.skill_name}\n" in p.skill_body
    assert "description:" in p.skill_body
    # persona references the right admin/store endpoint family
    assert "/api/" in p.skill_body


def test_unknown_profile_returns_none():
    assert get_profile("does-not-exist") is None


def test_agent_builder_profile_registered():
    p = get_profile("agent-builder")
    assert p is not None
    assert p.skill_name == "agnes-agent-builder"
    assert "builder_patch" in p.claude_md  # the trailer contract lives in the persona
    assert "AskUserQuestion" in p.claude_md  # when to ask, and when not to
    assert p.skill_body.startswith("---\n")


def test_artifact_discuss_profile_is_registered_and_takes_context():
    from app.chat.profile_context import profile_takes_context
    from app.chat.profiles import ARTIFACT_DISCUSS_SLUG

    p = get_profile("artifact-discuss")
    assert p is not None
    assert p.slug == ARTIFACT_DISCUSS_SLUG
    assert p.skill_name and p.skill_body.startswith("---\n")
    assert "artifact_read" in p.claude_md
    assert "artifact_comment" in p.claude_md
    assert profile_takes_context(ARTIFACT_DISCUSS_SLUG) is True


def test_artifact_discuss_persona_writes_for_the_documents_readers():
    """Live feedback on #2983: a comment titled "Proposed answers to the four
    open questions, from the live cost dashboard" and a body opening with
    "Drafted with Agnes against …" is written for the agent, not for the
    people who read the document. The persona says how to write, and how
    to confirm the write: by title and link, never a bare id."""
    from app.chat.profiles import ARTIFACT_COMPANION_SLUG, ARTIFACT_DISCUSS_SLUG

    p = get_profile(ARTIFACT_DISCUSS_SLUG)
    assert p is not None
    for surface in (p.claude_md, p.skill_body):
        assert "at most 8 words" in surface
        assert "conclusion" in surface
        assert "unit" in surface and "period" in surface
        assert "Drafted with Agnes" in surface, "the boilerplate is named so the model stops producing it"
        assert "artifact_title" in surface and "`url`" in surface
        assert "Your comment is on [<title>](<url>) (version N)" in surface
        assert "system records" in surface, "no signature — the author is recorded by the system"
    assert "never a bare thread or artifact id" in p.claude_md

    companion = get_profile(ARTIFACT_COMPANION_SLUG)
    assert companion is not None
    assert "read-only" in companion.claude_md
    assert "open this in the full chat to post it" in companion.claude_md
    assert "no `artifact_comment`" in companion.claude_md, "the companion still never writes"


def test_the_artifact_personas_cite_by_title_and_link_never_by_bare_id():
    """#2983: handed only an id, the model cited the artifact as that id in
    inline code. Both artifact personas (and their skills) now say to write
    `[title](url)` from the tool result, and that the title is author text."""
    for slug in ("artifact-discuss", "artifact-companion"):
        p = get_profile(slug)
        assert p is not None
        for text in (p.claude_md, p.skill_body):
            assert "[title](url)" in text, f"{slug}: no link-by-title rule"
            # review on #3017: `url` is null without a configured reader host;
            # the fallback is the title and version as text — still never
            # the bare id.
            assert "`url` is null" in text, f"{slug}: no rule for a result without a link"
            assert "`title (vN)`" in text, f"{slug}: the no-link fallback must be title + version"
            assert "never" in text and "bare id" in text, f"{slug}: does not forbid the bare id"
            assert "`title`" in text and "`url`" in text, f"{slug}: does not name the result fields"


def test_the_artifact_personas_let_the_server_carry_the_design_system_forward():
    from app.chat import profiles

    surfaces = []
    for p in profiles._PROFILES.values():
        surfaces += [p.claude_md, p.skill_body or ""]
    joined = "\n".join(surfaces)
    assert "re-send the head's `design_system`" not in joined
    assert "re-send its `design_system`" not in joined
    assert "design_system=…, summary=…" not in joined
    mentioning = [s for s in surfaces if "`design_system`" in s]
    assert mentioning, "the artifact personas still explain the design system"
    for surface in mentioning:
        assert "base version's `design_system`" in surface or "OMIT `design_system`" in surface or (
            "Do NOT send `design_system`" in surface
        )
