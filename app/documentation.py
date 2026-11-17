"""User documentation shipped inside every instance (``app/user_docs/``).

The pages are Markdown files that live with the code, so a change that alters
what a user sees updates its page in the same pull request, and the image
carries the docs that describe exactly the build it runs. They are served
four ways, all from this module:

* the web pages ``/documentation`` (index) and ``/documentation/{slug}``;
* ``GET /api/documentation`` (list / search) and
  ``GET /api/documentation/{slug}`` (one page as Markdown);
* ``agnes docs list [TERM]`` / ``agnes docs show <slug>``;
* the MCP tools ``documentation_search`` / ``documentation_get`` — which is
  how the chat agent answers "how do I …?" from the same text a person reads.

Instances differ, and the pages are written so that does not make them wrong:

* **Navigation.** Layouts differ per instance (a left rail, a top bar, custom
  navigation), so a page never says "click X in the sidebar". It names the
  page and links its path; ``tests/test_user_docs.py`` fails a link to a page
  that does not exist.
* **Branding.** ``{{ brand }}`` and ``{{ server_url }}`` are substituted at
  render time — the only two placeholders; an unknown one fails the test.
* **Optional features.** A page whose front matter says ``requires: <gate>``
  is listed and served only while that feature is on. Each gate is the SAME
  predicate that decides whether the feature's own navigation entry is drawn,
  read live on every call, so a page appears exactly when its feature does
  and an admin flipping the switch needs no restart.

The files are part of the image and never change at runtime, so they are
parsed once per process. Only the feature gates are read per call.
"""

from __future__ import annotations

import functools
import html
import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl

import yaml
from markdown_it import MarkdownIt

logger = logging.getLogger(__name__)

DOCS_DIR = Path(__file__).resolve().parent / "user_docs"

#: Index order. A page's ``section`` must be one of these.
SECTIONS: tuple[str, ...] = (
    "Getting started",
    "Working with data",
    "Using Agnes in your tools",
    "Building with Agnes",
    "Help and privacy",
    "For admins",
)

#: The only placeholders a page may use.
PLACEHOLDERS: tuple[str, ...] = ("brand", "server_url")

#: Slugs taken by other ``/documentation/*`` routes.
RESERVED_SLUGS: frozenset[str] = frozenset({"api"})

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_FRONT_MATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_FENCE_RE = re.compile(r"^(```|~~~).*?^\1[ \t]*$", re.MULTILINE | re.DOTALL)


def _gate_artifacts() -> bool:
    from app.web.nav_availability import artifacts_nav_enabled

    return artifacts_nav_enabled()


def _gate_data_apps() -> bool:
    from app.library_page import data_apps_nav_enabled

    return data_apps_nav_enabled()


def _gate_claude_enterprise_analytics() -> bool:
    from app.switches import switch_value

    return bool(switch_value("claude_enterprise_analytics"))


def _gate_monitored_indicators() -> bool:
    from app.switches import switch_value

    return bool(switch_value("monitored_indicators"))


def _gate_issue_reports() -> bool:
    from app.web.nav_availability import issue_reporting_available

    return issue_reporting_available()


def _gate_issue_triage() -> bool:
    from src.issue_triage import triage_on

    return triage_on()


def _gate_issue_participants() -> bool:
    from src.issue_participants import participants_on

    return participants_on()


def _gate_issue_responders() -> bool:
    from src.issue_responders import active_rubric

    return active_rubric() is not None


def _gate_agent_profiles() -> bool:
    from app.instance_config import get_agent_profiles_enabled

    return bool(get_agent_profiles_enabled())


def _gate_computers() -> bool:
    from src.computers.config import enabled

    return enabled()


def _gate_mcp_connector_ui() -> bool:
    from app.instance_config import get_mcp_connector_ui_enabled

    return bool(get_mcp_connector_ui_enabled())


def _gate_bigquery_passthrough() -> bool:
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    try:
        return bool(modes.any_bigquery_passthrough())
    except EnforcementUnresolvable:
        return False


def _gate_wallet() -> bool:
    from app.switches import switch_value

    return bool(switch_value("wallet"))


def _gate_chat_user_memory() -> bool:
    from app.chat.user_memory import chat_user_memory_available

    return chat_user_memory_available()


def _gate_voice_calls() -> bool:
    from app.switches import switch_value

    return bool(switch_value("voice_calls")) and _gate_agent_profiles()


def _gate_agent_chat_setup() -> bool:
    from src.agent_chat_setup.switch import enabled

    return enabled() and _gate_agent_profiles() and _gate_agent_conversations()


def _gate_plain_approval_cards() -> bool:
    from app.chat.approval_plain import enabled

    return enabled()


def _gate_approval_ask_again() -> bool:
    from app.chat.approval_timeout import enabled

    return enabled()


def _gate_quick_choices() -> bool:
    from app.switches import switch_value

    return bool(switch_value("quick_choices"))


def _gate_approval_levels() -> bool:
    from app.chat.approval_level import enabled

    return enabled()


def _gate_chat_artifact_sharing() -> bool:
    from app.chat.share_request import enabled

    return enabled()


def _gate_push_notifications() -> bool:
    from app.switches import switch_value

    return bool(switch_value("push_notifications"))


def _gate_agent_conversations() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_conversations")) and _gate_agent_profiles()


def _gate_chat_clear_command() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_clear_command"))


def _gate_agent_topics() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_topics")) and _gate_agent_conversations()


def _gate_autonomous_agent() -> bool:
    from app.agent_autonomy import autonomous_agent_enabled

    return autonomous_agent_enabled() and _gate_agent_profiles()


def _gate_chat_channels() -> bool:
    from src.chat_channels.config import channels_enabled

    return _gate_agent_profiles() and channels_enabled()


def _gate_channel_shared_context() -> bool:
    from app.switches import switch_value

    return _gate_chat_channels() and bool(switch_value("channel_shared_context"))


def _gate_collaborative_sessions() -> bool:
    from src.chat_channels.config import collaborative_sessions_enabled

    return _gate_chat_channels() and collaborative_sessions_enabled()


def _gate_chief_of_staff() -> bool:
    from src.chief_of_staff.provisioning import enabled

    return _gate_agent_profiles() and enabled()


def _gate_agent_panel() -> bool:
    from app.instance_config import get_agent_profiles_enabled
    from app.switches import switch_value

    return bool(switch_value("agent_panel")) and bool(get_agent_profiles_enabled())


def _gate_standing_instructions() -> bool:
    from app.switches import switch_value

    return bool(switch_value("standing_instructions"))


def _gate_agent_instruction_history() -> bool:
    from app.instance_config import get_agent_profiles_enabled
    from app.switches import switch_value

    return get_agent_profiles_enabled() and bool(switch_value("agent_instruction_history"))


def _gate_knowledge() -> bool:
    from app.instance_config import get_knowledge_enabled

    return bool(get_knowledge_enabled())


def _gate_knowledge_repository_sharing() -> bool:
    from src.knowledge_repository.shared import enabled

    return enabled()


def _gate_knowledge_repository() -> bool:
    from app.switches import switch_value

    return bool(switch_value("knowledge_repository"))


def _gate_scout_runtime() -> bool:
    from app.switches import switch_value

    return bool(switch_value("knowledge_repository")) and bool(switch_value("scout_runtime"))


def _gate_chat_data_overview() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_data_overview"))


def _gate_product_events() -> bool:
    from app.switches import switch_value

    return bool(switch_value("product_events"))


def _gate_people() -> bool:
    from src.people.switch import people_enabled

    return people_enabled()


def _gate_directory() -> bool:
    from src.directory.resolve import directory_enabled

    return directory_enabled()


def _gate_ops_export() -> bool:
    from app.switches import switch_value

    return bool(switch_value("ops_export"))


def _gate_notifications() -> bool:
    from src.repositories import use_pg

    return use_pg()


def _gate_news() -> bool:
    from app.instance_config import get_news_enabled

    return bool(get_news_enabled())


def _gate_agnes_features() -> bool:
    from app.instance_config import get_agnes_features_enabled

    return get_agnes_features_enabled()


def _gate_desktop_app_download() -> bool:
    from app.api.desktop_artifacts import download_enabled

    return download_enabled()


def _gate_agent_workflows() -> bool:
    from src.workflows import exposure

    return exposure.visible() and _gate_artifacts()


def _gate_agent_workflows_engine() -> bool:
    from src.workflows import exposure

    return exposure.instance_ops_on() and _gate_artifacts()


def _gate_workflow_data_reads() -> bool:
    from app.switches import switch_value

    return _gate_agent_workflows() and bool(switch_value("workflow_data_reads"))


def _gate_workflow_web_reads() -> bool:
    from app.switches import switch_value

    return _gate_agent_workflows() and bool(switch_value("workflow_web_reads"))


def _gate_metric_governance() -> bool:
    from app.instance_config import get_metric_governance_enabled

    return bool(get_metric_governance_enabled())


def _gate_corporate_memory_v2() -> bool:
    from src.corporate_memory.delivery import delivery_enabled

    return delivery_enabled()


def _gate_semantic_annotations() -> bool:
    from src.semantic.effective import annotations_enabled

    return annotations_enabled()


def _gate_artifact_knowledge_spaces() -> bool:
    from app.artifacts.knowledge import enabled

    return enabled()


def _gate_artifact_sheets() -> bool:
    from app.switches import switch_value

    return _gate_artifacts() and bool(switch_value("artifact_sheets"))


def _gate_home_dashboard() -> bool:
    from app.instance_config import get_home_dashboard_enabled

    return get_home_dashboard_enabled()


def _gate_agent_exchanges() -> bool:
    from src.agent_exchanges.settings import enabled

    return enabled()


def _gate_agent_handoffs() -> bool:
    from src.agent_handoffs.settings import enabled

    return enabled()


def _gate_company_decisions() -> bool:
    from app.web.nav_availability import company_decisions_available

    return company_decisions_available()


def _gate_copilot_background_runs() -> bool:
    from app.chat.copilot_background_runs import enabled

    return enabled()


def _gate_service_accounts_v2() -> bool:
    from src.service_accounts import service_accounts_v2_enabled

    return service_accounts_v2_enabled()


#: ``requires:`` values → the predicate that draws that feature's nav entry
#: (``app/web/router.py::_chrome_ctx``). A closed set: an unknown value in a
#: page's front matter fails the load test rather than hiding the page.
def _gate_graph_source_anchors() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_source_anchors"))


def _gate_semantic_dataset_links() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_dataset_links"))


def _gate_semantic_drafter_access() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_drafter_access"))


def _gate_data_app_autoscaling() -> bool:
    from app.switches import switch_value

    return bool(switch_value("data_app_autoscaling"))


def _gate_disk_guard() -> bool:
    from app.switches import switch_value

    return bool(switch_value("disk_guard"))


def _gate_grok_bot_skills() -> bool:
    from app.switches import switch_value

    return bool(switch_value("grok_bot_skills"))


def _gate_mcp_edge_identity() -> bool:
    from app.switches import switch_value

    return bool(switch_value("mcp_edge_identity"))


def _gate_artifact_live_cursors() -> bool:
    from app.artifacts.presence import switch_on

    return switch_on()


def _gate_artifact_guests() -> bool:
    from src.artifacts.guests import guests_enabled

    return _gate_artifacts() and guests_enabled()


def _gate_artifact_recently_opened() -> bool:
    from src.artifacts.recent_opens import enabled

    return _gate_artifacts() and enabled()


def _gate_google_chat_notifications() -> bool:
    from src.google_chat.secrets import enabled

    return enabled()


def _gate_teams_bot() -> bool:
    from services.teams_bot.config import teams_enabled

    return teams_enabled()


FEATURE_GATES: dict[str, Callable[[], bool]] = {
    "monitored_indicators": _gate_monitored_indicators,
    "teams_bot": _gate_teams_bot,
    "google_chat_notifications": _gate_google_chat_notifications,
    "graph_source_anchors": _gate_graph_source_anchors,
    "semantic_dataset_links": _gate_semantic_dataset_links,
    "semantic_drafter_access": _gate_semantic_drafter_access,
    "data_app_autoscaling": _gate_data_app_autoscaling,
    "disk_guard": _gate_disk_guard,
    "artifacts": _gate_artifacts,
    "artifact_knowledge_spaces": _gate_artifact_knowledge_spaces,
    "artifact_live_cursors": _gate_artifact_live_cursors,
    "artifact_recently_opened": _gate_artifact_recently_opened,
    "artifact_guests": _gate_artifact_guests,
    "artifact_sheets": _gate_artifact_sheets,
    "data_apps": _gate_data_apps,
    "agent_profiles": _gate_agent_profiles,
    "claude_enterprise_analytics": _gate_claude_enterprise_analytics,
    "issue_reports": _gate_issue_reports,
    "issue_triage": _gate_issue_triage,
    "issue_participants": _gate_issue_participants,
    "issue_responders": _gate_issue_responders,
    "mcp_connector_ui": _gate_mcp_connector_ui,
    "news": _gate_news,
    "agnes_features": _gate_agnes_features,
    "desktop_app_download": _gate_desktop_app_download,
    "agent_workflows": _gate_agent_workflows,
    "agent_workflows_engine": _gate_agent_workflows_engine,
    "workflow_data_reads": _gate_workflow_data_reads,
    "workflow_web_reads": _gate_workflow_web_reads,
    "metric_governance": _gate_metric_governance,
    "bigquery_passthrough": _gate_bigquery_passthrough,
    "notifications": _gate_notifications,
    "wallet": _gate_wallet,
    "channel_shared_context": _gate_channel_shared_context,
    "collaborative_sessions": _gate_collaborative_sessions,
    "chat_user_memory": _gate_chat_user_memory,
    "chat_data_overview": _gate_chat_data_overview,
    "agent_conversations": _gate_agent_conversations,
    "agent_topics": _gate_agent_topics,
    "chat_clear_command": _gate_chat_clear_command,
    "autonomous_agent": _gate_autonomous_agent,
    "chat_channels": _gate_chat_channels,
    "agent_panel": _gate_agent_panel,
    "computers": _gate_computers,
    "chief_of_staff": _gate_chief_of_staff,
    "standing_instructions": _gate_standing_instructions,
    "agent_instruction_history": _gate_agent_instruction_history,
    "corporate_memory_v2": _gate_corporate_memory_v2,
    "voice_calls": _gate_voice_calls,
    "agent_chat_setup": _gate_agent_chat_setup,
    "approval_levels": _gate_approval_levels,
    "chat_artifact_sharing": _gate_chat_artifact_sharing,
    "plain_approval_cards": _gate_plain_approval_cards,
    "approval_ask_again": _gate_approval_ask_again,
    "quick_choices": _gate_quick_choices,
    "push_notifications": _gate_push_notifications,
    "semantic_annotations": _gate_semantic_annotations,
    "company_decisions": _gate_company_decisions,
    "copilot_conversation_background_runs": _gate_copilot_background_runs,
    "product_events": _gate_product_events,
    "people": _gate_people,
    "directory": _gate_directory,
    "ops_export": _gate_ops_export,
    "knowledge": _gate_knowledge,
    "knowledge_repository": _gate_knowledge_repository,
    "knowledge_repository_sharing": _gate_knowledge_repository_sharing,
    "scout_runtime": _gate_scout_runtime,
    "home_dashboard": _gate_home_dashboard,
    "agent_exchanges": _gate_agent_exchanges,
    "agent_handoffs": _gate_agent_handoffs,
    "grok_bot_skills": _gate_grok_bot_skills,
    "mcp_edge_identity": _gate_mcp_edge_identity,
    "service_accounts_v2": _gate_service_accounts_v2,
}


class DocumentationError(ValueError):
    """A page in ``app/user_docs/`` is malformed."""


@dataclass(frozen=True)
class DocPage:
    slug: str
    title: str
    summary: str
    section: str
    order: int
    body: str
    requires: str | None = None
    audience: str = "everyone"

    def prose(self) -> str:
        """The body with fenced code blocks removed — a shell ``# comment``
        is not a heading, and a command is not a link or a direction."""
        return _FENCE_RE.sub("", self.body)

    def headings(self) -> list[str]:
        return [m.group(1).strip() for m in re.finditer(r"^#{2,3} +(.+)$", self.prose(), re.MULTILINE)]


def _parse(path: Path) -> DocPage:
    text = path.read_text(encoding="utf-8")
    match = _FRONT_MATTER_RE.match(text)
    if not match:
        raise DocumentationError(f"{path.name}: missing front matter")
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        raise DocumentationError(f"{path.name}: front matter is not a mapping")
    slug = path.stem
    if not _SLUG_RE.match(slug) or slug in RESERVED_SLUGS:
        raise DocumentationError(f"{path.name}: invalid or reserved slug {slug!r}")
    for key in ("title", "summary", "section"):
        if not isinstance(meta.get(key), str) or not meta[key].strip():
            raise DocumentationError(f"{path.name}: front matter needs a non-empty {key!r}")
    if meta["section"] not in SECTIONS:
        raise DocumentationError(f"{path.name}: unknown section {meta['section']!r}")
    order = meta.get("order", 100)
    if not isinstance(order, int):
        raise DocumentationError(f"{path.name}: 'order' must be an integer")
    requires = meta.get("requires")
    if requires is not None and requires not in FEATURE_GATES:
        raise DocumentationError(f"{path.name}: unknown 'requires' gate {requires!r}")
    audience = meta.get("audience", "everyone")
    if audience not in ("everyone", "admin"):
        raise DocumentationError(f"{path.name}: 'audience' must be 'everyone' or 'admin'")
    body = text[match.end() :].strip() + "\n"
    for name in _PLACEHOLDER_RE.findall(body + meta["title"] + meta["summary"]):
        if name not in PLACEHOLDERS:
            raise DocumentationError(f"{path.name}: unknown placeholder {{{{ {name} }}}}")
    return DocPage(
        slug=slug,
        title=meta["title"].strip(),
        summary=meta["summary"].strip(),
        section=meta["section"],
        order=order,
        body=body,
        requires=requires,
        audience=audience,
    )


@functools.cache
def all_pages() -> tuple[DocPage, ...]:
    """Every page on disk, in index order, regardless of feature gates."""
    pages = [_parse(p) for p in sorted(DOCS_DIR.glob("*.md"))]
    return tuple(sorted(pages, key=lambda p: (SECTIONS.index(p.section), p.order, p.slug)))


def _feature_on(gate: str) -> bool:
    try:
        return bool(FEATURE_GATES[gate]())
    except Exception:
        # A gate that cannot be read hides its page, the same way the nav
        # predicates it wraps fall back to "entry not drawn".
        logger.warning("documentation: feature gate %r unreadable; hiding its pages", gate, exc_info=True)
        return False


def visible_pages() -> list[DocPage]:
    """Pages whose feature is on for this instance right now."""
    return [p for p in all_pages() if p.requires is None or _feature_on(p.requires)]


def get_page(slug: str) -> DocPage | None:
    """A visible page by slug, or ``None`` (unknown, or its feature is off)."""
    return next((p for p in visible_pages() if p.slug == slug), None)


def substitute(text: str, *, brand: str, server_url: str) -> str:
    values = {"brand": brand, "server_url": server_url}
    return _PLACEHOLDER_RE.sub(lambda m: values.get(m.group(1), m.group(0)), text)


#: In-app pages that exist only while a feature is on — each redirects away
#: (or its tab is not drawn) when it is off. A link to one from an ungated
#: page is reduced to its text on an instance with that feature off, the same
#: way a link to a hidden docs page is. Keyed by path, or by ``path#anchor``
#: for a tab of an otherwise ungated page. ``tests/test_user_docs.py`` checks
#: every key is a live route and every gate is in FEATURE_GATES.
GATED_PATHS: dict[str, str] = {
    "/agents": "agent_profiles",
    "/apps": "data_apps",
    "/certified-queries": "metric_governance",
    "/artifacts": "artifacts",
    "/decisions": "company_decisions",
    "/knowledge": "knowledge",
    "/me/artifact-watches": "artifacts",
    "/me/issues": "issue_reports",
    "/me/issues?scope=shared": "issue_participants",
    "/me/issues?scope=assigned": "issue_responders",
    "/admin/issues": "issue_reports",
    "/admin/issues/triage": "issue_triage",
    "/mcp-connect": "mcp_connector_ui",
    "/news": "news",
    "/features": "agnes_features",
    "/features/whats-new": "agnes_features",
    "/metric-catalog": "metric_governance",
    "/inbox": "notifications",
    "/dashboard": "home_dashboard",
    "/memory/items": "corporate_memory_v2",
    "/channels/new": "chat_channels",
}

LINK_TITLE = r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?"""
LINK_TEXT = r"((?:[^\[\]]|\[[^\[\]]*\])+)"
_LINK_RE = re.compile(r"\[" + LINK_TEXT + r"\]\((/[^)\s]*)" + LINK_TITLE + r"\)")
_CODE_SPAN_RE = re.compile(r"(`+).*?(?<!`)\1(?!`)", re.DOTALL)
_BLOCK_PARSER = MarkdownIt("commonmark")


def outside_code(markdown: str, fn: Callable[[str], str]) -> str:
    starts = [0, *(m.end() for m in re.finditer(r"\r\n|\r|\n", markdown)), len(markdown)]
    blocks = [
        (t.type, starts[min(t.map[0], len(starts) - 1)], starts[min(t.map[1], len(starts) - 1)])
        for t in _BLOCK_PARSER.parse(markdown)
        if t.type in ("fence", "code_block", "inline") and t.map
    ]
    out: list[str] = []
    pos = 0
    for kind, start, end in blocks:
        block = markdown[start:end]
        out += [fn(markdown[pos:start]), _outside_code_spans(block, fn) if kind == "inline" else block]
        pos = end
    out.append(fn(markdown[pos:]))
    return "".join(out)


def _outside_code_spans(markdown: str, fn: Callable[[str], str]) -> str:
    spans: list[str] = []

    def _mask(m: re.Match[str]) -> str:
        spans.append(m.group(0))
        return f"\x00{len(spans) - 1}\x00"

    masked = _CODE_SPAN_RE.sub(_mask, markdown.replace("\x00", "\ufffd"))
    return re.sub("\x00([0-9]+)\x00", lambda m: spans[int(m.group(1))], fn(masked))


def live_slugs() -> set[str]:
    return {p.slug for p in visible_pages()} | RESERVED_SLUGS


def link_is_live(target: str, visible_slugs: set[str]) -> bool:
    path, _, anchor = target.partition("#")
    path, _, query = path.partition("?")
    path = path.rstrip("/") or "/"
    if path.startswith("/documentation/"):
        return path.removeprefix("/documentation/") in visible_slugs
    pairs = [f"{path}?{name}={value}" for name, value in parse_qsl(query.replace("&amp;", "&"))]
    keys = [path, *pairs, *([f"{path}#{anchor}"] if anchor else [])]
    return all(_feature_on(GATED_PATHS[key]) for key in keys if key in GATED_PATHS)


ANCHOR_RE = re.compile(r'<a\b[^>]*?\bhref="(?P<href>[^"]*)"[^>]*>(?P<text>.*?)</a>', re.DOTALL)
_SCHEME_OR_FRAGMENT_RE = re.compile(r"^(?:#|[a-z][a-z0-9+.-]*:)", re.IGNORECASE)


def unlink_html(rendered: str, keep: Callable[[str], bool]) -> str:
    return ANCHOR_RE.sub(lambda m: m.group(0) if keep(html.unescape(m["href"])) else m["text"], rendered)


def render_curated(markdown: str | None, *, html_source: bool = False) -> str:
    """:func:`app.markdown_render.render_safe` for text an author wrote for
    this instance, with every link that would answer 404 here reduced to its
    text: a relative path (a repository file), a switched-off in-app page or a
    hidden docs page."""
    from app.markdown_render import render_safe

    rendered = render_safe(markdown, html_source=html_source)
    if "href=" not in rendered:
        return rendered
    slugs = live_slugs()

    def keep(href: str) -> bool:
        if href.startswith("//"):
            return True
        if href.startswith("/"):
            return link_is_live(href, slugs)
        return _SCHEME_OR_FRAGMENT_RE.match(href) is not None

    return unlink_html(rendered, keep)


def page_markdown(page: DocPage, *, brand: str, server_url: str) -> str:
    """``page``'s body ready to show on this instance: placeholders
    substituted, and a link whose destination is switched off here — a hidden
    docs page, or an in-app page in :data:`GATED_PATHS` — reduced to its
    text, so no page links into a 404 or a redirect home."""
    return substitute(drop_dead_links(page.body, live_slugs()), brand=brand, server_url=server_url)


def drop_dead_links(markdown: str, visible_slugs: set[str]) -> str:
    def _link(m: re.Match[str]) -> str:
        return m.group(0) if link_is_live(m.group(2), visible_slugs) else m.group(1)

    return outside_code(markdown, lambda part: _LINK_RE.sub(_link, part))


# ── Rendering ────────────────────────────────────────────────────────────


def _anchor(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


# ── Search ───────────────────────────────────────────────────────────────

_WORD_RE = re.compile(r"[a-z0-9]+")


_STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "can",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "my",
        "of",
        "on",
        "or",
        "the",
        "to",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
        "your",
    ]
)
_MD_LINK_RE = re.compile(r"\[([^\[\]]*)\]\([^)]*\)")


def _snippet(prose: str, terms: list[str], *, brand: str, width: int = 200) -> str:
    """The prose line matching the most terms, with its Markdown stripped.

    Lines are MATCHED as the instance shows them (brand substituted) but
    CLEANED before substitution, so Markdown stripping never eats characters
    that belong to the brand itself (an ``Acme_AI`` stays ``Acme_AI``)."""
    best, best_hits = "", 0
    for line in prose.splitlines():
        text = line.strip()
        if not text or text.startswith("#") or set(text) <= set("|-: "):
            continue
        shown = substitute(text, brand=brand, server_url="").lower()
        hits = sum(t in shown for t in terms)
        if hits > best_hits:
            best, best_hits = text, hits
    clean = re.sub(r"[`*_]", "", _MD_LINK_RE.sub(r"\1", best)).strip(" -|>")
    clean = substitute(clean, brand=brand, server_url="")
    return clean[:width] + ("…" if len(clean) > width else "")


def search(query: str, *, brand: str, limit: int = 10) -> list[tuple[DocPage, int, str]]:
    """Rank visible pages against ``query``: ``(page, score, snippet)``.

    A plain weighted term count — title 5, summary 3, headings 2, body 1 per
    term (capped at 5), scaled by the term's rarity across pages, plus 8 when
    the whole phrase appears — over the words
    that carry meaning ("how do I connect" searches for "connect"). That is
    all sixteen hand-written pages need, and it is linear-time over untrusted
    input. An empty query lists every visible page.

    Scored against the text as this instance SHOWS it — ``{{ brand }}``
    substituted with ``brand`` — so a rebranded instance's own name finds
    the pages titled with it; the snippet is substituted the same way.
    """
    words = _WORD_RE.findall(query.lower())
    terms = list(dict.fromkeys([w for w in words if w not in _STOP_WORDS] or words))
    pages = visible_pages()
    if not terms:
        return [(p, 0, "") for p in pages[:limit]]
    phrase = " ".join(terms) if len(terms) > 1 else ""

    # A word on every page ("access", "data") tells pages apart less than a
    # rare one ("token"), so each term is weighted by how few pages carry it.
    def _shown(text: str) -> str:
        return substitute(text, brand=brand, server_url="")

    shown = {
        p.slug: (
            _shown(p.title).lower(),
            _shown(p.summary).lower(),
            _shown(" ".join(p.headings())).lower(),
            _shown(p.body),
        )
        for p in pages
    }
    texts = [f"{t} {su} {b.lower()}" for t, su, _h, b in shown.values()]
    weight = {t: 1.0 + math.log(len(pages) / (1 + sum(t in text for text in texts))) for t in terms}
    ranked = []
    for page in pages:
        title, summary, heads, shown_body = shown[page.slug]
        body = shown_body.lower()
        score = round(
            sum(
                weight[t] * (5 * (t in title) + 3 * (t in summary) + 2 * (t in heads) + min(body.count(t), 5))
                for t in terms
            )
        )
        if phrase and any(phrase in field for field in (title, summary, heads, body)):
            score += 8
        if score:
            ranked.append((page, score, _snippet(page.prose(), terms, brand=brand)))
    ranked.sort(key=lambda r: -r[1])
    return ranked[:limit]


def sections(pages: list[DocPage]) -> list[tuple[str, list[DocPage]]]:
    """``pages`` grouped by section, in index order, empty sections dropped."""
    grouped = [(s, [p for p in pages if p.section == s]) for s in SECTIONS]
    return [(s, ps) for s, ps in grouped if ps]
