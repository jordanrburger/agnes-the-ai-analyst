"""Unified switch registry — every operator-facing toggle in one place.

Before this module, gating lived in six unrelated mechanisms: the
`FEATURE_FLAGS` registry, hand-copied boolean resolvers, enum resolvers with
their own typo behavior, env-only switches with inline truthy parsing,
deployment-time selection, and the admin field metadata in
`app/api/admin.py`. A switch's editability was decided in one file and
justified in another — a test.

Everything a switch needs is declared here. `_EDITABLE_SECTIONS`, the admin
field metadata, the settings panel and the operator documentation all derive
from this tuple; none of them restates it.

Import direction is one-way: this module must not import
`app.instance_config` at module level — that module imports this one. The
local imports inside `switch_value` are deliberate and have precedent in
`src/analytics_backend.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

#: Effect classes — what the system can do with a new value.
#:   live    — read per request; a save takes effect immediately.
#:   restart — read at boot; a save is stored and applies after a restart.
#:   deploy  — not a section of instance.yaml at all; it is what the
#:             container was started with. Nothing to write.
EFFECTS = ("live", "restart", "deploy")

#: Display groups in the settings panel. Independent of `editable`: a
#: `product` row can still be read-only.
CATEGORIES = ("product", "operations", "locked")

#: Kinds `switch_value` knows how to resolve: `bool` coerces through the
#: shared truthy-parsing rule, `int` parses (falling back to `default` on a
#: bad value), `select` validates against `options` (per `on_invalid`).
#: Anything else falls through the bottom of that dispatch and comes back as
#: a lowercased string with no coercion at all — the trap that lets a
#: typo'd `kind="boolean"` return the truthy string `"false"` instead of a
#: coerced `False`. `test_switches.py` asserts every entry's `kind` is one of
#: these.
KINDS = ("bool", "int", "select")

#: What `switch_value` does with a `select` switch's unrecognized value:
#: `default` falls back silently (the common case), `raise` fails loudly at
#: read time (use for a switch where guessing wrong is worse than crashing,
#: e.g. a backend selector). `test_switches.py` asserts every entry's
#: `on_invalid` is one of these.
ON_INVALID = ("default", "raise")

PURPOSES = ("rollout", "kill", "config")


@dataclass(frozen=True)
class Switch:
    """One operator-facing toggle.

    `effect` and `editable` are deliberately orthogonal: `effect` states what
    the system *can* do with a new value, `editable` whether we *offer* one.
    A switch is locked for one of three reasons — nothing to write
    (`effect="deploy"`), a deliberate security lock, or an unmet dependency —
    and `lock_reason` is what the product shows the operator in each case.

    `editable` has no default and every entry must state it explicitly.
    `POST /api/admin/server-config` validates only the SECTION name and then
    deep-merges the patch, so `editable=True` on one switch makes the whole
    section — every key in it, not just this switch's — admin-writable. A
    class default would make that a silent side effect of adding a `Switch`
    rather than a decision stated at each call site.
    """

    name: str
    config_keys: tuple[str, ...]
    env_var: str
    kind: str
    default: Any
    effect: str
    category: str
    description: str
    editable: bool
    purpose: Literal["rollout", "kill", "config"]
    issue: int | None = None
    introduced: str | None = None
    default_on_since: str | None = None
    options: tuple[str, ...] = ()
    danger: bool = False
    lock_reason: str = ""
    on_invalid: str = "default"
    #: Non-None for a switch whose *running* value is NOT read from the
    #: merged config `switch_value()` resolves from. `chat` and
    #: `chat_approvals` are the current examples: `app/main.py` boots them
    #: via `load_chat_config(DATA_DIR/state/instance.yaml)` — the writable
    #: server-config overlay file alone, never the static `config/
    #: instance.yaml` base `switch_value()` would also consult. The value
    #: here is the attribute name on `ChatConfig` holding the resolved flag
    #: (e.g. `"enabled"`, `"approvals_enabled"`).
    #:
    #: A switch that sets this must never be read through `switch_value()` —
    #: doing so would silently answer from the wrong source (it could return
    #: True for an instance that only set the flag in the static base, while
    #: the runtime it actually gates has it off). `switch_value()` raises
    #: rather than risk that; read the switch through its own runtime path
    #: instead (`app/api/admin.py::_chat_flag_runtime_view` for the two
    #: chat flags today).
    runtime_view: str | None = None


SWITCHES: tuple[Switch, ...] = (
    Switch(
        name="studio",
        purpose="config",
        config_keys=("studio", "enabled"),
        env_var="AGNES_STUDIO_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Authoring Studio surface: /admin/studio, its per-domain builders, the "
            "/admin/studio/suggestions moderation queue, their nav + command-palette "
            "entries, and the public suggestion API. OFF by default since the admin "
            "cleanup — the Studio's authoring jobs are done by the Library builders "
            "(/library '+ New') now, so a second authoring surface offered two ways to "
            "do one thing. The pages are intact, not deleted: set "
            "AGNES_STUDIO_ENABLED=1 (or `studio.enabled: true`) to bring the whole "
            "surface back."
        ),
    ),
    # The three surfaces retired alongside Studio in the same admin cleanup.
    # All under `features` rather than a section each: they are UI-visibility
    # switches with no other configuration of their own, and a top-level yaml
    # section holding exactly one boolean is a section nobody can guess the
    # name of. Every one of them hides UI ONLY — the /api/admin/news/*,
    # /api/admin/knowledge-digests/* and marketplace-publish APIs behind them
    # keep serving, so the CLI and the digest scheduler job are unaffected.
    Switch(
        name="news",
        purpose="config",
        config_keys=("features", "news_enabled"),
        env_var="AGNES_NEWS_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "In-product news: the /admin/news editor, the /news reader, the /home "
            '"What\'s new" strip, and their nav + command-palette entries. Off by '
            "default since the admin cleanup. Hides UI only — /api/admin/news/* keeps "
            "serving, and a published version is preserved, so turning this back on "
            "restores the surface with its content intact."
        ),
    ),
    Switch(
        name="knowledge_digests",
        purpose="config",
        config_keys=("features", "knowledge_digests_enabled"),
        env_var="AGNES_KNOWLEDGE_DIGESTS_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Maintained knowledge digests admin page (/admin/knowledge-digests) and its "
            "nav entry. Off by default since the admin cleanup. Hides that PAGE only: "
            "/api/admin/knowledge-digests/*, `agnes admin digest`, the digest scheduler "
            "job and `agnes pull`'s digest delivery all keep working, so an instance "
            "already running digests keeps running them headlessly."
        ),
    ),
    Switch(
        name="contribute_skill",
        purpose="config",
        config_keys=("features", "contribute_skill_enabled"),
        env_var="AGNES_CONTRIBUTE_SKILL_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The paste-a-SKILL.md publish page (/admin/contribute-skill) and its nav "
            'entry — the landing target for an external "Load skill to Agnes" button. '
            "Off by default since the admin cleanup: the Library's skill builder "
            "(/library '+ New') is the supported path, and this page duplicated it with "
            "a worse flow. While it is off, a stale external button lands on the home "
            "page rather than a publish form."
        ),
    ),
    Switch(
        name="store_moderation",
        purpose="config",
        config_keys=("features", "store_moderation_enabled"),
        env_var="AGNES_STORE_MODERATION_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Moderation & Trust hub (/admin/store) and its nav + command-palette "
            "entries. Off by default: its three zones each have a better door — "
            "submission review is its own nav row (/admin/store/submissions), "
            "marketplace curation is /admin/marketplaces, and entity verification "
            "already has its own switch (store.verification_enabled), so the hub was "
            "a landing page for links the column already carries. Hides UI only: "
            "/api/admin/share-requests* and the store APIs keep serving, so an admin "
            "can still decide a queued agent share by API while the page is hidden."
        ),
    ),
    Switch(
        name="issue_reports",
        purpose="rollout",
        introduced="2026-09-29",
        config_keys=("features", "issue_reports_enabled"),
        # No environment override: a NEW knob is changed by an admin on the
        # running instance (CLAUDE.md → "New configuration values"), so the
        # overlay and instance.yaml are its only sources — an env var here
        # would let a fleet-wide export outrank the admin-editable switch
        # this exists to be.
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            'The "Report a problem" rail/user-menu entry, its dialog, /me/issues '
            "and /admin/issues. Off by default: the feature shipped ahead "
            "of an agreed support channel and reached every instance, including ones "
            "that already had one, with no way to withhold it. Hides UI only: "
            "/api/issues/* keeps serving, so a report already filed stays visible to "
            "its author and to admins via the API, and turning this on restores the "
            "surface with nothing lost. Still requires a Postgres-backed instance "
            "underneath (issue_reports/issue_comments are a PG-only table pair, A3 "
            "ratchet) — opting in on DuckDB keeps the button hidden."
        ),
    ),
    Switch(
        name="google_group_source",
        purpose="rollout",
        issue=4561,
        introduced="2026-11-05",
        config_keys=("features", "google_group_source"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Google Workspace as an admin-managed group source: /api/admin/group-sources/google lets an admin "
            "save the Workspace admin address, group prefix and admin group, store a service-account key in the "
            "vault so the sync runs off GCP, test one address and turn the source on or off, and a sync that "
            "finds the person deleted from Workspace clears their Google memberships. Off: group sync is driven "
            "by the AGNES_GOOGLE_GROUP_PREFIX, AGNES_GROUP_ADMIN_EMAIL, GOOGLE_ADMIN_SDK_SUBJECT and "
            "GOOGLE_ADMIN_SDK_SA_EMAIL environment variables exactly as before, group_sources.google in "
            "instance.yaml is ignored and the admin routes answer 404."
        ),
    ),
    Switch(
        name="sharepoint_scope_load",
        purpose="rollout",
        issue=7726,
        introduced="2026-11-18",
        config_keys=("features", "sharepoint_scope_load"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "First load of one SharePoint scope on a library the connection has never walked: "
            "POST /api/admin/sharepoint/connections/{id}/scopes/load and `agnes admin sharepoint scope load` walk "
            "only that library, after which the content delta lists it once and ingests what the connection's "
            "scopes on it cover, without a crawl of the whole connection. Off: the route answers 404."
        ),
    ),
    Switch(
        name="sharepoint_site_registration",
        purpose="rollout",
        issue=7693,
        introduced="2026-11-17",
        config_keys=("features", "sharepoint_site_registration"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "SharePoint site registration: a service account named on a SharePoint connection, with a token "
            "carrying write:sharepoint-sites:<connection-id>, adds, removes and lists that connection's sites by URL "
            "(GET/POST/DELETE /api/sharepoint/connections/{id}/sites, `agnes admin sharepoint site`). Each site "
            "gets its own collection, named after the site and granted to the connection's preset groups (none "
            "set: 409 no_preset_groups), and the next scheduled crawl picks it up. Removing a site, or Graph confirming the app's grant on a registered site is gone "
            "(403/404 on a fresh lookup), purges the site's documents, chunks, extracted facts and collection. "
            "Off: the routes answer 404 and a registered site whose grant is revoked is only reported in the "
            "crawl's scope errors."
        ),
    ),
    Switch(
        name="session_topic_name_fit_check",
        purpose="rollout",
        issue=4330,
        introduced="2026-11-09",
        config_keys=("features", "session_topic_name_fit_check"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "After each refit, Conversation Topics whose name no longer matches their conversations are asked "
            "whether the name still fits, and renamed when it does not. At most "
            "session_analysis.taxonomy.max_name_fit_checks_per_run LLM calls per refit; pinned names never change. "
            "Warm refits also start each extra cluster where it cuts total distance the most, rather than on the "
            "farthest conversation, so new Topics survive. Off: only Topics whose centroid moved are rechecked, and "
            "extra clusters start on the farthest conversation."
        ),
    ),
    Switch(
        name="inline_agent_output",
        purpose="rollout",
        issue=6766,
        introduced="2026-11-06",
        config_keys=("features", "inline_agent_output"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agent chat keeps the work in the main column: while the agent works one progress line names the step "
            "in use and replaces itself, and finished steps collapse into one summary line with no step list or "
            '"Ran a command". On the Agents page the side panel opens closed, has no Runs tab, and run details '
            "show in the chat; run history stays on the agent's schedules and in admin. Off: the step group and the "
            "Runs tab work as before."
        ),
    ),
    Switch(
        name="agent_first_prompts",
        purpose="rollout",
        issue=6788,
        introduced="2026-11-07",
        config_keys=("features", "agent_first_prompts"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An agent you have not talked to yet opens with its greeting (or one line on what it does) and "
            "suggested first prompts from the data it reaches, instead of an empty page. Off: the empty page. "
            "Read on every page load."
        ),
    ),
    Switch(
        name="compact_agent_panel",
        purpose="rollout",
        issue=6793,
        introduced="2026-11-07",
        config_keys=("features", "compact_agent_panel"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The agent's side panel on the Agents page becomes a narrow column of small cards you can collapse, "
            "each shown only once it has something in it: about the agent, what it works with, its activity, work "
            "in progress, outputs, schedule and spending. About fields save as you leave them, with Undo. "
            "Off: the wider tabbed panel. Read on every page load."
        ),
    ),
    Switch(
        name="simple_agents_list",
        purpose="rollout",
        issue=6791,
        introduced="2026-11-07",
        config_keys=("features", "simple_agents_list"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Agents page list becomes one flat list: Agnes on top with her own ongoing conversation, then your "
            "agents by recent activity, each with its picture, its name and a mark only when it needs you. Rename "
            "and delete sit in a row menu, New agent asks for a name, and templates open from there. Off: the "
            "grouped list with its views, filters and Templates tab. Read on every page load."
        ),
    ),
    Switch(
        name="person_initials_avatars",
        purpose="rollout",
        issue=7252,
        introduced="2026-11-11",
        config_keys=("features", "person_initials_avatars"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A person without a profile photo shows their initials on a soft tint from the identity palette, hashed "
            "from their email so they keep one colour on every page; a sign-in photo or Gravatar shows over it. "
            "Off: the design system's generated face. Read on every page load."
        ),
    ),
    Switch(
        name="quick_search",
        purpose="rollout",
        issue=6992,
        introduced="2026-11-09",
        config_keys=("features", "quick_search"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Ctrl/Cmd K and the rail's search open one palette that finds the agents you can use (by name and "
            "role), your conversations with them (by agent and last message) and words from your earlier "
            "plain chats with Agnes, and opens the one you pick. Off: they open the classic search. Read on every page load."
        ),
    ),
    Switch(
        name="answer_card",
        purpose="rollout",
        issue=6794,
        introduced="2026-11-07",
        config_keys=("features", "answer_card"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            'The shipped workspace prompt gains an "Answer card" section: an answer with one headline number '
            "declares it in its sources block as kpi, period, compare and filter lines, and the chat returns the "
            "parsed card with the message's sources, which the web chat, Teams and Slack (with slack_rich_replies "
            "also on) draw as a number tile. "
            "Off: the section is left out and no card is returned."
        ),
    ),
    Switch(
        name="short_answers",
        purpose="rollout",
        issue=6725,
        introduced="2026-11-06",
        config_keys=("features", "short_answers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            'The shipped workspace prompt gains a "How to answer" section: the default chat agent leads with the '
            "answer, stays under about 120 words unless asked for detail, and drops process narration, repeated "
            "table contents and closing summaries. Agents with their own instructions get the same rule appended. "
            "Off: neither is added."
        ),
    ),
    Switch(
        name="agent_chat_setup",
        purpose="rollout",
        issue=6753,
        introduced="2026-11-06",
        config_keys=("features", "agent_chat_setup"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A person can ask an agent in a live chat (web, Slack or Teams) to create a new agent for them. "
            "The agent creates it at once, without an approval card, through the `create_agent_from_conversation` "
            "MCP tool (`POST /api/v1/conversational-agents`), and answers with the new agent's name as a link to "
            "its conversation; the chat's card opens the agent's page. The new agent is ready, owned by the person and never "
            "reaches beyond the person's and the current agent's access. It is named from its stated purpose, "
            "and gets a generated name only when the request gives neither a name nor a purpose. Scheduled, "
            "delegated and shared turns are refused. The workspace prompt tells agents that a request to create "
            "an agent, bot or assistant means this lasting agent, never a subagent in the session. Off: the tool "
            "is hidden, the prompt says nothing about it and the route answers 404. A person also creates, edits "
            "and duplicates agents from Claude and the CLI with their own credential; agent runs are refused. "
            "Off: creating or duplicating there needs the web session."
            " A new agent's conversation opens with its setup questions (what to do, what to check before acting), "
            "and a person changes any agent they own from chat with `agent_settings_update` "
            "(`POST /api/v1/agent-settings-changes`): applied at once with an Undo in their own live turn, a proposal "
            "they confirm on a card otherwise and for a critical change; `my_settings_update` and `my_schedule_set` "
            "outside the owner's turn also become proposals. Every setting the agent builder edits has this chat path "
            "(status, artifact instructions, team channels, run limits, monthly token cap, runtime and review, triggers, unattended tools, "
            "sharing, spending, voice calls, approval level, pause, copy, template, delete; `agent_settings_get` reads "
            "them), and `agent_secret_offer` shows a card whose secure form takes the agent's tokens and secrets "
            "outside the chat."
            " On an agent they own, a person also adds a connection by clicking: the chat box's + menu (Connection) and, with `compact_agent_panel`, the Works with card's Add open a picker of the registered services, and the chosen one shows the same connection card as the `connection_offer` tool."
        ),
    ),
    Switch(
        name="approval_levels",
        purpose="rollout",
        issue=6779,
        introduced="2026-11-06",
        config_keys=("features", "approval_levels"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Each person chooses how much their agents may do without asking, in their own settings with an "
            "override per agent: always ask (the default), everything except critical (what they ask for in a "
            "live chat runs without an approval card) or everything (also scheduled, triggered and delegated "
            "runs). Deleting an agent, sharing with everyone and plans always ask; spending over a wallet budget "
            "stays refused by the wallet. An agent owner's tool pre-approvals also skip the card in the owner's "
            "live chats. On an agent shared with you, your own level counts. Off: every card asks as before and "
            "pre-approvals apply only to unattended runs."
        ),
    ),
    Switch(
        name="agent_surface_parity",
        purpose="rollout",
        issue=6978,
        introduced="2026-11-09",
        config_keys=("features", "agent_surface_parity"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A person manages their agents' handoffs, approval level, settings changes and connection access "
            "requests from the CLI and from their Claude connector too, not only in the web chat. Agent runs "
            "still never allow, raise or confirm anything for themselves. Off: those routes keep accepting only "
            "the web session or a full-surface personal token, and the new MCP tools are hidden."
        ),
    ),
    Switch(
        name="chat_artifact_sharing",
        purpose="rollout",
        issue=6789,
        introduced="2026-11-07",
        config_keys=("features", "chat_artifact_sharing"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            'A person shares an artifact from the chat ("share this report with Pavel", "give the Sales group '
            'edit access"). In their own live chat (web, Slack or Teams), sharing with people or groups, changing '
            "their role or removing them happens at once without an approval card, and the web chat shows what "
            "changed with an Undo. A person can be named by full name when it fits exactly one person. Sharing "
            "with everyone or publicly, scheduled, triggered and delegated runs, and an artifact's own chat still "
            "ask. Off: every share asks as before, people are named by email and there is no Undo."
        ),
    ),
    Switch(
        name="settings_follow_approval_level",
        purpose="rollout",
        issue=7614,
        introduced="2026-11-16",
        config_keys=("features", "settings_follow_approval_level"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An agent's changes to its own settings and schedules from the person's live chat follow the "
            "person's approval level for that agent: always ask makes every change a card; everything except "
            "critical applies it at once with Undo and puts critical ones on a card; everything applies it at "
            "once with Undo, schedules too. Adding or changing a schedule and changing an existing check-before "
            "line are critical. Deleting the agent, raising its own autonomy (a looser approval level, more "
            "unattended tools), sharing it with everyone and removing every allowed-action limit always ask. A "
            "settings change that touches schedules is confirmed or undone only in the browser. Sharing an "
            "artifact from chat skips the card only in a chat with the person's own agent or the default chat. "
            "Without approval levels on, everyone counts as everything except critical. Needs agent_chat_setup, "
            "whose cards carry the proposals. Off: settings changes "
            "in the owner's live chat apply at once unless they widen the agent's reach, as before."
        ),
    ),
    Switch(
        name="quick_choices",
        purpose="rollout",
        issue=6795,
        introduced="2026-11-07",
        config_keys=("features", "quick_choices"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A chat question or approval card that needs the person takes the keyboard while it is open: number "
            "keys choose an option or decide (1 allow, 2 deny; where an approval offers Allow for this chat, 2 "
            "allows this exact action again in this chat and 3 denies; never while approval levels decide), Enter "
            "continues, Esc is the safe answer (skip the question, deny the action), and after the last choice focus "
            "goes to the next open card or back to the message box. The card does not take focus from a message box "
            "that already holds text. A thumbs-down opens a What was wrong? card: reasons ticked by number, a "
            "comment, an option to report the answer to the admins, and Send and fix the answer, which asks the "
            "agent to redo it. The workspace prompt gets a section on when to ask (only when the reading changes the "
            "result), offering at most 3 described options with the best first, and plans of at most 5 steps with a "
            "time estimate. When the agent can't help it says why as `cant_help:` in its sources block, and the web "
            "chat shows a Can't help card with its two next steps on keys 1 and 2. Off: the cards and the prompt "
            "behave as before."
        ),
    ),
    Switch(
        name="plain_approval_cards",
        purpose="rollout",
        issue=6777,
        introduced="2026-11-06",
        config_keys=("features", "plain_approval_cards"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            'Every chat approval card says in one plain sentence what the agent wants to do ("Send a Slack '
            'message to #sales: …", "Run a command in your workspace: …"), for Agnes tools, connected MCP tools '
            "and sandbox commands alike. A tool without its own wording gets a sentence built from its name and "
            "up to three main arguments, each cut to 120 characters; secret-looking arguments are never quoted. "
            "The raw call stays under Details. Off: only artifact tools get a plain sentence."
        ),
    ),
    Switch(
        name="approval_ask_again",
        purpose="rollout",
        issue=6968,
        introduced="2026-11-09",
        config_keys=("features", "approval_ask_again"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An approval card nobody answered in time stays in the web chat as timed out, says what was not "
            "done and offers Try again, which sends a message asking the agent to request it again (a fresh "
            "card; nothing runs without it). It is rebuilt from history after a reload. The agent ends such a "
            "web turn without writing anything, keeps one short sentence on Slack and Teams, and retries only "
            'when the person asks. Off: the card shows only "Expired" and is gone after a reload, '
            "and the agent explains the timeout itself."
        ),
    ),
    Switch(
        name="semantic_drafter_access",
        purpose="rollout",
        issue=6583,
        introduced="2026-11-05",
        config_keys=("features", "semantic_drafter_access"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "GET /api/admin/semantic-coverage marks each uncovered table the semantic-drafter identity cannot "
            "read with drafter_access (the reason, and the smallest Data Package holding it), and "
            "POST /api/admin/semantic-coverage/drafter-access lets an admin grant the 'Semantic drafter' system "
            "group those packages, so the next auto-draft sweep drafts the tables. Off: coverage rows carry no "
            "drafter_access and the grant route answers 404; the sweep still skips tables it cannot read."
        ),
    ),
    Switch(
        name="mcp_edge_identity",
        purpose="rollout",
        issue=6723,
        introduced="2026-11-06",
        config_keys=("features", "mcp_edge_identity"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The streamable MCP endpoint trusts a signed identity assertion from an identity-aware edge proxy "
            "(for example Cloudflare Access): a request carrying an assertion for the configured "
            "mcp_edge_identity audience runs as the matching active user, through a short-lived token of the "
            "edge client, which sees only allowlisted read-only tools (every tool the account may use, "
            "narrowed by the allowlist, with mcp_edge_full_tools on); every call is audited. Off: the "
            "assertion header is ignored and the endpoint accepts only its own OAuth tokens and PATs."
        ),
    ),
    Switch(
        name="mcp_edge_full_tools",
        purpose="rollout",
        issue=7572,
        introduced="2026-11-16",
        default_on_since="2026-11-16",
        config_keys=("features", "mcp_edge_full_tools"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An agent that reaches MCP through the edge identity (mcp_edge_identity) gets the same tools as "
            "any other MCP connection of that account: tools that change things, and admin tools when the "
            "account is an admin. mcp_edge_identity.tool_allowlist is then the only narrowing: a set list "
            "serves exactly the listed tools, an empty one every tool the account may use. Off: only "
            "allowlisted read-only tools are served and admin tools stay closed."
        ),
    ),
    Switch(
        name="data_app_autoscaling",
        purpose="rollout",
        introduced="2026-11-05",
        issue=6648,
        config_keys=("features", "data_app_autoscaling_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The background agent that reviews hosted apps and their logs on a "
            "schedule and resizes a backend that is too small or needlessly large, "
            "telling admins what it changed. Off by default while it proves itself: "
            "turning it on starts in the mode set by data_app_autoscaling_mode, which "
            "itself defaults to dry_run, so nothing is resized until an admin opts in."
        ),
    ),
    Switch(
        name="data_app_autoscaling_mode",
        purpose="config",
        config_keys=("features", "data_app_autoscaling_mode"),
        env_var="",
        kind="select",
        options=("dry_run", "notify_only", "auto"),
        default="dry_run",
        effect="live",
        category="product",
        editable=True,
        description=(
            "What the autoscaling agent does with a decision: dry_run records "
            "and reports what it would change, notify_only also tells admins and "
            "suggests the new size, auto applies the resize and tells admins. Read only "
            "while data_app_autoscaling_enabled is on."
        ),
    ),
    Switch(
        name="data_app_autoscaling_interval_minutes",
        purpose="config",
        config_keys=("features", "data_app_autoscaling_interval_minutes"),
        env_var="",
        kind="int",
        default=1440,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Minutes between autoscaling runs (5-1440). Read by the scheduler on every tick. Used only while data_app_autoscaling_enabled is on."
        ),
    ),
    Switch(
        name="data_app_autoscaling_cooldown_minutes",
        purpose="config",
        config_keys=("features", "data_app_autoscaling_cooldown_minutes"),
        env_var="",
        kind="int",
        default=60,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Minutes an app is left alone after the agent resized it (0-1440). Read on every run. Used only while data_app_autoscaling_enabled is on."
        ),
    ),
    Switch(
        name="data_app_autoscaling_daily_cap",
        purpose="config",
        config_keys=("features", "data_app_autoscaling_daily_cap"),
        env_var="",
        kind="int",
        default=2,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Most resizes the agent makes to one app per day (1-10). Read on every run. Used only while data_app_autoscaling_enabled is on."
        ),
    ),
    Switch(
        name="native_table_definition_push",
        purpose="rollout",
        issue=6089,
        introduced="2026-10-30",
        config_keys=("features", "native_table_definition_push"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "POST /api/admin/metadata/{table_id}/push writes the saved column descriptions into the Keboola "
            "table definition (PUT /v2/storage/branch/default/tables/{id}/definition, one storage job per table, "
            "marked user-authored so Output Mapping keeps them) and stops pushing the base type for a typed "
            "table. The Keboola connector also reads the column types of a typed table (Parquet schema, pandas "
            "dtypes, date and decimal columns) from its native definition. Off: the push posts KBC.description "
            "and KBC.datatype.basetype column metadata as before, which Storage mirrors into the native field, "
            "and the connector reads KBC.datatype column metadata for every table."
        ),
    ),
    Switch(
        name="admin_queue_skips_linked_reports",
        purpose="rollout",
        issue=5736,
        introduced="2026-10-27",
        config_keys=("features", "admin_queue_skips_linked_reports"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An issue report that reached the support tracker no longer waits in the admins' Needs you: it gets "
            "no admin item, an item already open for it is marked handled with 'Sent to the support tracker', "
            "and the /admin count leaves it out. Clearing its tracker link while it is open brings it back as "
            "new, which is also how a report with a stale link returns. It stays listed on /admin/issues. Off: "
            "every report that is not resolved waits for the admins, as before."
        ),
    ),
    Switch(
        name="keboola_precision_notice",
        purpose="rollout",
        issue=5723,
        introduced="2026-11-02",
        config_keys=("features", "keboola_precision_notice"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A partitioned Keboola table with NUMERIC, DECIMAL or NUMBER columns keeps them as floating "
            "point, so large values can lose digits. On: the Tables page marks such a table with a "
            "precision notice naming the columns, and the admin registry carries them in precision_notice. "
            "Off: nothing is shown. The table's data is the same either way."
        ),
    ),
    Switch(
        name="issue_reply_follow_up",
        purpose="rollout",
        issue=5629,
        introduced="2026-10-26",
        config_keys=("features", "issue_reply_follow_up"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A reply on an issue report whose support ticket was closed for good opens a follow-up "
            "ticket: the reply is stored, the outbound sender asks the support intake to move the "
            "report (op rebind) before delivering it, and the earlier key shows as 'follows <key>'. "
            "Needs a support intake that answers op rebind. Off: such a report refuses replies with "
            "409 replies_closed, as before."
        ),
    ),
    Switch(
        name="support_pull_inbound",
        purpose="rollout",
        issue=7392,
        introduced="2026-11-13",
        config_keys=("features", "support_pull_inbound"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Lets support.inbound be set to pull: an instance the support tracker cannot reach asks it for "
            "changes every support.pull_interval seconds (op changes) and applies them the way POST "
            "/api/support/changes does, so the mirror works both ways with no inbound route. Needs a support "
            "intake that answers op changes. Off: support.inbound is read as push, as before."
        ),
    ),
    Switch(
        name="support_inbound",
        purpose="config",
        config_keys=("support", "inbound"),
        env_var="",
        kind="select",
        options=("push", "pull"),
        default="push",
        effect="live",
        category="product",
        editable=True,
        description=(
            "How support tracker changes reach this instance. push: the tracker calls POST "
            "/api/support/changes, authenticated with the push secret. pull: this instance asks the tracker "
            "for them every support.pull_interval seconds with the intake secret, and needs no push secret "
            "or inbound route. pull takes effect only while the support_pull_inbound switch is on."
        ),
    ),
    Switch(
        name="store_review_gates",
        purpose="rollout",
        issue=5854,
        introduced="2026-10-28",
        config_keys=("features", "store_review_gates"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Store's AI review reads up to 256 KB of a bundle (64 KB per file) instead of 50 KB (8 KB per "
            "file) and is told content it was not shown never raises the risk; a bundle it could not read in full "
            "waits for an admin instead of being approved or read as a security block; a security block from the "
            "first model needs a second review on the next tier to stand; an unchanged resubmission reuses the "
            "earlier verdict; a description that follows an earlier review's rewrite passes; and the submitter "
            "sees which gate blocked (security, size, content quality). Off: the previous single 50 KB review."
        ),
    ),
    Switch(
        name="issue_triage",
        purpose="rollout",
        issue=5835,
        introduced="2026-10-28",
        config_keys=("features", "issue_triage"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Issue triage: an admin defines a rubric of responders (an instance group, or the support "
            "tracker) and a coordinators group (`agnes admin issue rubric`). While the rubric is "
            "on, a new issue report waits for triage from the moment it is filed, a background job "
            "assigns it a responder, and only a report assigned to the support tracker is sent there. "
            "A report the instance withholds from outside services goes straight to the coordinators. "
            "A report sent to the support tracker names the responder triage first picked and, when a person "
            "reassigned it there, who and when. "
            "Reports filed before the rubric was switched on are sent as before. Admins see each "
            "responder's open reports, the reports waiting for triage and how often triage was unsure or "
            "failed on /admin/issues/triage. Off: a new report is sent "
            "to the support tracker as before, a report already assigned keeps its responder, and the rubric "
            "routes answer 404. Live, read on every call."
        ),
    ),
    Switch(
        name="issue_responders",
        purpose="rollout",
        issue=6012,
        introduced="2026-10-30",
        config_keys=("features", "issue_responders"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Responder queues for issue reports, with issue triage on and its rubric on: a member of a "
            "group the rubric names as a responder, or of the coordinators group, sees the reports assigned "
            "to that group on /me/issues under Assigned to my teams, and can reply to, resolve and reassign "
            "them without being an admin, and gets a Needs you item when one is assigned to the group. A "
            "reassign names another responder and a reason, is refused when the report changed since it was "
            "read, and sends a report reassigned to the support tracker there; moving a report the support "
            "tracker already holds is refused. A resolve is refused the same way when the report changed since "
            "it was read. The responder history, with each resolve and reopen and the name of whoever declined "
            "a report in the support tracker, is shown to responders and admins only. "
            "Off, or with issue triage or its rubric off: only admins work other people's reports, as before. "
            "Live, read on every call."
        ),
    ),
    Switch(
        name="issue_withdraw",
        purpose="rollout",
        issue=6136,
        introduced="2026-10-31",
        config_keys=("features", "issue_withdraw"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Withdraw an issue report from the support tracker, with issue responders on: reassigning a report "
            "the support tracker holds on a ticket to a group or the coordinators releases the ticket's key at "
            "once (nothing more is sent to it, and its later changes apply nothing), tells the support intake to "
            "close the ticket as withdrawn (op withdraw, retried until it answers), and clears the report's link "
            "on the answer. The coordinators also respond to the reports the support tracker holds: they see "
            "them under Assigned to my teams, read and reply to them as an admin does, and can withdraw them. "
            "Needs a support intake that answers op withdraw. Off: such a move is refused with "
            "withdraw_not_available, as before. A withdraw already recorded is still sent and held. Live, read "
            "on every call."
        ),
    ),
    Switch(
        name="issue_relink",
        purpose="rollout",
        issue=6157,
        introduced="2026-10-31",
        config_keys=("features", "issue_relink"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Send an issue report that left the support tracker back to it, with issue responders on: "
            "reassigning a report support declined, or one withdrawn here, to the support tracker lifts the "
            "release of its key in the same move (no new ticket is filed meanwhile), tells the support intake to "
            "take the report again (op rebind naming the released key, retried until it answers), and links the "
            "report to the key the intake answers, so held replies and files flow there. Support reopens its "
            "ticket, or opens a follow-up. A withdraw still being sent refuses the move with withdraw_pending. "
            "Needs a support intake that takes relinks (reopens a declined ticket and files a follow-up for a "
            "withdrawn one on op rebind): turn it on only once it does. Off: such a move is refused with "
            "declined_by_support or withdrawn_from_support, as before. A relink already recorded is still sent. "
            "Live, read on every call."
        ),
    ),
    Switch(
        name="issue_participants",
        purpose="rollout",
        issue=6164,
        introduced="2026-10-31",
        config_keys=("features", "issue_participants"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Participants on issue reports: the reporter, a responder of the report or an admin adds a user of "
            "this instance to a report (at most 20). A participant sees the report as the reporter does, with "
            "its comments, page and screenshot, replies on it, gets the reporter's reply and status "
            "notifications, finds it under Shared with me on My reports, and reads it in the analyst tables "
            "agnes_issues and agnes_issue_comments. A participant can leave; the reporter, responders and "
            "admins can remove one. Adds and removals are shown to responders and admins only. For a report the "
            "support tracker holds, participants are added to and removed from the ticket (op participant) and "
            "their replies go there; the ticket's request participants who use this instance join the report. "
            "Needs a support intake that takes participants: turn it on only once it does. Off: only the "
            "reporter, the report's responders and admins see a report, as before; participants already added "
            "are kept and get their access back when it is on again; adds and removals already queued for the "
            "support tracker are still sent. Live, read on every call."
        ),
    ),
    Switch(
        name="issue_awaiting_reporter",
        purpose="rollout",
        issue=6412,
        introduced="2026-11-03",
        config_keys=("features", "issue_awaiting_reporter"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Mark an issue report as waiting on its reporter: an admin, or with issue responders on a responder of "
            "the report, moves an open report to awaiting_customer, and the reporter and participants get the "
            'notification "Waiting for your reply". A reply from the reporter or a participant, or the same staff '
            "taking it back, returns it to open. Refused for a report the support tracker holds, whose status the "
            "tracker sets. Each move and return is in the responder history. Off: the action is not offered and its "
            "routes answer 404, and a reply leaves the status as it is. Live, read on every call."
        ),
    ),
    Switch(
        name="issue_responder_reply_items",
        purpose="rollout",
        issue=7447,
        introduced="2026-11-13",
        config_keys=("features", "issue_responder_reply_items"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "With issue responders on, a reply by the reporter or a participant on a report assigned to a responder "
            "group gives the group's members a Needs you item, one per report and person, unless the report is "
            "resolved. A reply from the group or an admin, marking it waiting on the reporter, a resolve or a "
            "reassign closes it. Not for a report assigned to the support tracker. Off: a reply "
            "notifies nobody on the responding side, as before. Live, read on every call."
        ),
    ),
    Switch(
        name="issue_duplicates",
        purpose="rollout",
        issue=6172,
        introduced="2026-11-01",
        config_keys=("features", "issue_duplicates"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Mark an issue report a duplicate of another, with issue responders and participants on: a responder "
            "of the duplicate or an admin names the original report and a reason. The duplicate is resolved here "
            'and reads "Tracked in #N" to its reporter, and replies on it are refused with a pointer to the '
            "original. Its reporter and participants join the original as participants, up to the original's 20 "
            "(whoever would pass the limit, or cannot see the original, is left out and listed in the original's "
            "participant history). A duplicate the support tracker holds on a ticket is withdrawn from it (op "
            "withdraw naming the original), which needs issue withdraw on: with it off, marking such a report is "
            "refused with withdraw_not_available. The mark, its reason and the merge are shown to responders and "
            "admins only. Off: the action is gone and its route answers 404; reports already marked stay resolved "
            "and keep refusing replies, and a withdraw already recorded is still sent. Live, read on every call."
        ),
    ),
    Switch(
        name="issue_connectors",
        purpose="rollout",
        issue=7448,
        introduced="2026-11-14",
        config_keys=("features", "issue_connectors"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Issue Connectors: an admin registers a program that carries issue reports between this instance and a "
            "chat or ticketing tool, and hands its token to whoever runs it. Each connector is its own service "
            "account, and its token works only on the connector API. Off: the admin routes and the connector API "
            "answer 404 and the admin MCP tools are hidden; connectors already registered are kept and work again "
            "when it is on. Live, read on every call."
        ),
    ),
    Switch(
        name="issue_answer_first",
        purpose="rollout",
        issue=7488,
        introduced="2026-11-14",
        config_keys=("features", "issue_answer_first"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Automated answers: with Issue Connectors and issue triage on, a triaged report waits for the "
            "instance's answer-first connector (set with `agnes admin issue connector update <name> "
            "--answers-first`) before it reaches its responder; with no answer before the connector's timeout "
            "(default 15 minutes) it is routed as before. Reports to a sensitive rubric responder and reports "
            "withheld from connectors are never held. Off: no report is held and a connector cannot be set to "
            "answer first; holds already running time out and route. Live, read on every call."
        ),
    ),
    Switch(
        name="knowledge_search_relevance_floor",
        purpose="rollout",
        issue=5272,
        introduced="2026-10-22",
        config_keys=("features", "knowledge_search_relevance_floor"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Knowledge and collection search return only results that match the query: a "
            "document chunk needs a content-word match of at least knowledge.retrieval.min_lexical "
            "(default 0.3) or a cosine of at least knowledge.retrieval.min_cosine (default 0.58), "
            "question words such as what, is, the do not count as a match for chunks, tables, "
            "metrics and plugins, and the combined search shows each hit's own score instead of "
            "a 0 to 1 rescale per source. Off: every candidate is returned, the weakest of each "
            "source reads 0.0 and the strongest 1.0."
        ),
    ),
    Switch(
        name="access_policy_native_preview",
        purpose="rollout",
        issue=5288,
        introduced="2026-10-26",
        config_keys=("access_policies", "native_preview_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Access-policy previews (POST /api/admin/registry/{id}/policy/preview, "
            "preview-groups and preview-matrix; agnes admin table-policy preview) of a "
            "query_mode='remote' BigQuery table run on BigQuery itself: the policy body as "
            "a live read transpiles it, the persona's identity bound as query parameters, "
            "row counts over the whole table, the before/after sample over one block-sampled "
            "window, every job labelled like /api/query. Each call is dry-run first and "
            "refused past access_policies.native_preview_max_bytes or "
            "access_policies.native_preview_max_personas. Off: previews of such a table run on "
            "the server's local DuckDB connection, which reads the table through the BigQuery "
            "extension."
        ),
    ),
    Switch(
        name="mcp_skill_read",
        purpose="rollout",
        issue=6910,
        introduced="2026-11-08",
        config_keys=("features", "mcp_skill_read"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An MCP client can read one marketplace skill's full instructions with the skill_read tool, "
            "in parts that fit the tool output budget, and the MCP server instructions tell it to load a "
            "matching skill before acting; agnes marketplace skill read prints the same text. Off: the "
            "single-skill read answers 404, the tool is not listed and the server instructions do not "
            "mention it; the skills tool is unchanged."
        ),
    ),
    Switch(
        name="mcp_passthrough_cap",
        purpose="rollout",
        issue=4458,
        introduced="2026-10-21",
        config_keys=("features", "mcp_passthrough_cap"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A tool result from a registered MCP source larger than mcp.passthrough_max_chars "
            "is shortened, with a note saying so, before it reaches the chat model: a list "
            "keeps whole items with a count, anything else is cut as text. Off: results "
            "reach the model exactly as the source returned them."
        ),
    ),
    Switch(
        name="mcp_passthrough_images",
        purpose="rollout",
        issue=7430,
        introduced="2026-11-13",
        config_keys=("features", "mcp_passthrough_images"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An image a registered MCP source's tool returns reaches the agent as an image, "
            "after a check of its type, size and dimensions (the mcp.passthrough_image_* settings). "
            "Images from a tool with personal fields and from an error result are withheld. "
            "Off: only the text of a tool result reaches the agent, as before."
        ),
    ),
    Switch(
        name="agent_glass_avatars",
        purpose="rollout",
        introduced="2026-10-21",
        issue=5314,
        config_keys=("features", "agent_glass_avatars_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Glass-bot avatars for named agents: a body colour and shape that identify the agent, "
            "picked so an owner's agents are easy to tell apart. Owners can change the look or ask Agnes to choose "
            "again. Off: agents keep the single-colour avatar they have today and the avatar "
            "routes answer 404. Needs agent profiles on: while they are off, agents keep the single-colour "
            "avatar. Choices are stored only on a Postgres-backed instance; on DuckDB "
            "the keyword look is computed on the fly and an owner's override is unavailable."
        ),
    ),
    Switch(
        name="home_dashboard",
        purpose="rollout",
        introduced="2026-10-21",
        issue=5313,
        config_keys=("features", "home_dashboard_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Home page at /dashboard (what needs you, your agents' results, recent chats, "
            "a calendar card) and its rail item. On, the sidebar also leads with one 'Ask or "
            "search' field in place of New chat and Search (⌘K and ⇧⌘O open it), groups its rows "
            "and moves Wallet into the account menu. Unset, it follows new_look: whoever "
            "sees the new look gets Home. Off: /dashboard keeps "
            "redirecting to Chat, or to the Library without a chat grant. Hides UI only."
        ),
    ),
    Switch(
        name="home_usage_numbers",
        purpose="rollout",
        introduced="2026-11-03",
        issue=5313,
        config_keys=("features", "home_usage_numbers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Usage numbers on Home: the Add numbers dialog offers counted usage figures (questions "
            "asked and agent runs finished, over the last 30 days against the 30 before) that need no "
            "artifact. Everyone can pin their own; admins can also pin the instance-wide ones and "
            "active people. Off: the dialog shows artifact numbers only and a usage tile already "
            "pinned shows as unavailable. Needs home_dashboard on and a Postgres-backed instance."
        ),
    ),
    Switch(
        name="home_numbers_guided_add",
        purpose="rollout",
        introduced="2026-11-05",
        issue=5313,
        config_keys=("features", "home_numbers_guided_add"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A guided way to add a number on Home: with nothing pinned, Your numbers stays on Home "
            "with its Add a number button instead of a Start here card, the Add numbers dialog says "
            "in plain words what a person can do when there is nothing to pick, and asking Agnes to "
            "track a number is typed inside the dialog and opens a chat that is already working on "
            "it. Off: the dialog and Start here behave as before. Hides UI only."
        ),
    ),
    Switch(
        name="home_semantic_metric_numbers",
        purpose="rollout",
        introduced="2026-11-05",
        issue=5313,
        config_keys=("features", "home_semantic_metric_numbers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Metrics on Home: the Add numbers dialog lists the semantic-layer metrics the "
            "person may read, and a pinned one shows as a live number computed from the metric's own SQL "
            "with the person's access, table access policies included. Off: the dialog shows no metrics "
            "and a metric already pinned shows as unavailable. Needs home_dashboard on and a "
            "Postgres-backed instance."
        ),
    ),
    Switch(
        name="monitored_indicators",
        purpose="rollout",
        introduced="2026-11-15",
        issue=7509,
        config_keys=("features", "monitored_indicators"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Shared and personal monitored indicators, scheduled contextual agent assessments, "
            "Home attention and management through REST, CLI and MCP. Existing and new Home pins "
            "automatically select personal monitoring; unpinning stops it. Requires Postgres."
        ),
    ),
    Switch(
        name="library_knowledge_map",
        purpose="rollout",
        introduced="2026-10-22",
        issue=5315,
        config_keys=("features", "library_knowledge_map"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A 'What Agnes knows' card at the top of the Library's All view: a live map of the "
            "Knowledge Graph (entities and how they connect, only what the reader may see), with "
            "a panel per entity listing its connections and the documents behind it. Needs `graph` "
            "on; with an empty graph the card stays hidden. Hides UI only."
        ),
    ),
    Switch(
        name="new_look",
        purpose="rollout",
        introduced="2026-10-22",
        issue=5321,
        config_keys=("features", "new_look"),
        env_var="",
        kind="select",
        options=("off", "preview", "on"),
        default="off",
        effect="live",
        category="product",
        editable=True,
        description=(
            "The new look: a tinted shell with a raised content panel, one type scale and accent, "
            "the sidebar ordered by use, the Home page, and the chat, chat list, Inbox count and switched-off page "
            "behaviours that come with it. off: nobody gets it and ?look=next does nothing. preview: "
            "a person opts in per browser with ?look=next and back with ?look=current. on: everyone "
            "gets it, and ?look=current still takes one browser back to today's look."
        ),
    ),
    Switch(
        name="artifacts_apps_merged",
        purpose="rollout",
        introduced="2026-10-22",
        issue=5322,
        config_keys=("features", "artifacts_apps_merged_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Apps folded into Artifacts: /apps opens Artifacts filtered to apps, the Apps rail row "
            "hides, and Artifacts lists apps with Kind and Hosting filters. Needs Artifacts and data "
            "apps on. Off: /apps is its own page and Artifacts lists only pages."
        ),
    ),
    Switch(
        name="plugins_destination",
        purpose="rollout",
        introduced="2026-10-22",
        issue=5323,
        config_keys=("features", "plugins_destination_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A Plugins page in the sidebar for skills, plugins and connections, with the Library "
            "keeping data and knowledge only; old Library and marketplace links open Plugins, and a "
            "skill or plugin a person publishes is added to their own stack. Off: /plugins is not "
            "reachable and the Library keeps its Overview, skills, plugins and connections."
        ),
    ),
    Switch(
        name="knowledge",
        purpose="rollout",
        introduced="2026-10-29",
        issue=6717,
        config_keys=("features", "knowledge_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Adds Brain to the menu: definitions, decisions and what Agnes learned in one place, grouped "
            "into topics, in place of Library and Decisions. Old Decisions, Memory and Semantic layer links "
            "open the matching Brain page. Off: /knowledge is not reachable and Library and Decisions stay. "
            "Shipped for everyone either way: plainer Decisions pages with a Decided by people picker, decision "
            "requests that name who asked and who decides (new `domain_name`, `requested_by_name`, "
            "`decider_names` and `decider_ids` fields), Inbox notices in plain words that say area instead of "
            "domain, centred side-menu pages, and map legends where Shift+Enter, a double-click or press and "
            "hold shows only one type."
        ),
    ),
    Switch(
        name="agents_inbox_next",
        purpose="rollout",
        introduced="2026-10-22",
        issue=5324,
        config_keys=("features", "agents_inbox_next_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agents and Inbox workflow: Inbox items resolved in place with Undo and keyboard keys "
            "(j, k, a, Enter, Esc), a Today digest of agent runs on Agents and Inbox "
            "(GET /api/v1/agent-runs/recent), one-click fixes on a failed run card, and run reading "
            "on Agents: a resizable agent panel with Expand, long reports folded in the chat, run "
            "rows that open in place and tables that fade at a cut edge. Off: Inbox and Agents work "
            "as before and the recent-runs endpoint answers 404."
        ),
    ),
    Switch(
        name="data_app_query_cost",
        purpose="rollout",
        introduced="2026-10-23",
        issue=4999,
        config_keys=("features", "data_app_query_cost"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Query cost per hosted data app: every query an app sends is stamped with the app's "
            "slug on its audit row and as a `data_app` job label on BigQuery, and the app's "
            "page shows a Query cost section (queries, data scanned and billed, split by person), "
            "also readable with `agnes app query-cost` and the `data_app_query_cost` MCP tool. "
            "Off: audit rows and warehouse jobs are exactly as before, the section is not on the "
            "page and the route, command and tool say tracking is off. Rows written while it was "
            "off carry no slug and never appear in the report."
        ),
    ),
    Switch(
        name="chat_data_overview",
        purpose="rollout",
        introduced="2026-10-02",
        config_keys=("features", "chat_data_overview"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Chat on the kai-agent provider starts each conversation with a data overview "
            "in its workspace (.claude/rules/agnes_data.md): the caller's tables ordered by "
            "their own query history, columns for the ones they use, and metric SQL, plus "
            "the semantic-model files under semantic/<slug>/. The agent is then told to plan "
            "from that overview and to call catalog/schema only for what it does not show. "
            "Off: the workspace and the instructions are exactly as before. No effect on the "
            "docker provider or on a laptop workspace."
        ),
    ),
    Switch(
        name="chat_user_memory",
        purpose="rollout",
        introduced="2026-10-02",
        config_keys=("features", "chat_user_memory"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Web chat on the kai-agent provider remembers its user between conversations: "
            "the agent saves a note (a standing preference, what the person works on) "
            "automatically and the user can undo or edit it, and saved notes are loaded into "
            "every later conversation. Each user can choose to be asked before a note is saved, "
            "turn memory off for themselves or start a single conversation without it. "
            "Requires a Postgres-backed instance and agent "
            "profiles; on DuckDB the switch does nothing. Off: saved notes are kept and unused."
        ),
    ),
    Switch(
        name="personal_memory_capture",
        purpose="rollout",
        introduced="2026-10-13",
        config_keys=("features", "personal_memory_capture"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Session analysis proposes notes to each person from what they said about themselves, their work "
            "and the people they work with, including lasting facts about their own life and dated events in it, "
            "up to six a conversation, in conversations they typed themselves (web chat and Slack direct "
            "messages). Never health, beliefs, ethnic origin, sexual orientation or gender identity, politics, "
            "union membership, criminal record, romantic life, money, plans to leave a job or another person's "
            "own life. Under the person's Save automatically setting a note is saved when a model check of "
            "the note alone finds a fact about them, not an instruction and not a sensitive topic; any other "
            "note, and every note under Ask before saving, waits on their notes page. "
            "Requires corporate memory, session "
            "analysis and chat user memory to be on, and a Postgres-backed instance. Off: no personal note is "
            "proposed; notes already saved stay."
        ),
    ),
    Switch(
        name="personal_notes_sensitive_screen",
        purpose="rollout",
        issue=4846,
        introduced="2026-10-29",
        config_keys=("features", "personal_notes_sensitive_screen"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Admins can screen the notes personal capture saved automatically before a given time for sensitive "
            "topics (`agnes admin memory notes screen`): the term screens personal capture uses now are counted, "
            "and only when asked a model labels each note with one category. The answer is counts by category "
            "and by owner, never a note's text. With --archive the notes the model labelled sensitive are taken "
            "out of use, each owner is told once and can restore them. Requires a Postgres-backed instance. Off: "
            "the command is refused."
        ),
    ),
    Switch(
        name="agent_memory_capture",
        purpose="rollout",
        introduced="2026-10-15",
        config_keys=("features", "agent_memory_capture"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "What session analysis finds people teaching a named agent in its conversations also becomes a "
            "note in that agent's notebook: under the agent's auto memory mode it is saved when a model check "
            "of the note alone finds a fact about the work, not an instruction, not about a person and not "
            "sensitive; otherwise it waits for the owner to approve. A note meant for everyone still goes to "
            "the organisation's review, marked with the agent it came from. Requires corporate memory and agent "
            "profiles, and a Postgres-backed instance. Off: what people teach named agents goes only to the "
            "organisation's review, as before."
        ),
    ),
    Switch(
        name="copilot_conversations",
        purpose="rollout",
        issue=6338,
        introduced="2026-11-05",
        config_keys=("features", "copilot_conversations"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Enables the Copilot conversation engine with automatic lightweight replies, plan mode and bounded "
            "background work. Requires Docker, the selected Copilot harness, Postgres, durable chat turns, "
            "durable agent jobs and run cancellation. Those switches remain independent; "
            "this rollout does not override them. Off: no new Copilot model dispatch or background work. "
            "Enable only after every gateway and worker runs the compatible release."
        ),
    ),
    Switch(
        name="copilot_model_providers",
        purpose="rollout",
        issue=7074,
        introduced="2026-11-10",
        config_keys=("features", "copilot_model_providers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Copilot conversations on a named provider's models. On, together with `llm_model_routing`, an agent "
            "on the Copilot chat engine that pins a model an `openai_compat` or `openai` named provider lists in "
            "`ai.providers` runs its conversations on that provider: the broker sends each call to the "
            "provider's `base_url`, or to OpenAI for an `openai` provider (which also needs "
            "`inprocess_llm_runtime`), with the provider's own key from the vault, or to Vertex AI with the "
            "server's Google credentials for a `vertex` provider's models that are not Claude, checks the agent's "
            "budgets and "
            "records the call in `llm_calls` under the provider's name. A provider's optional `reasoning_effort` "
            "(low, medium or high) is sent with every call; without it the model is sent no reasoning effort. "
            "The same holds for every conversation with no pinned model once `chat.copilot.conversation.model` "
            "or `chat.copilot.work.model` names such a model. "
            "The three automatic model tiers (`chat.copilot.routing`) take such models too, all three from named "
            "providers that speak one wire. Fast replies and background runs stay on Claude. Off: the Copilot engine "
            "accepts Claude models only, and a call for a named provider's model is refused without contacting "
            "the provider. Needs the sandbox image of the same release. Read on every call."
        ),
    ),
    Switch(
        name="copilot_model_choice",
        purpose="rollout",
        issue=7205,
        introduced="2026-11-11",
        config_keys=("features", "copilot_model_choice"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A person's model choice for a Copilot conversation. On, a web conversation on the Copilot chat "
            "engine whose agent pins no model can be held to one of the models `chat.copilot.choice.models` "
            "lists: `PUT /api/chat/sessions/{chat_id}/model` sets or clears the choice, `POST /api/chat/sessions` "
            "takes it on creation, and `GET /api/chat/models` lists what may be chosen. A conversation with a "
            "chosen model runs on it as one fixed model, like an agent that pins it, and the broker refuses its "
            "model calls for any other model. A change is refused while a reply is in progress. Off: no model "
            "can be chosen and a stored choice is ignored. Read on every call."
        ),
    ),
    Switch(
        name="chat_durable_turns",
        purpose="rollout",
        introduced="2026-10-09",
        default_on_since="2026-11-05",
        config_keys=("features", "chat_durable_turns"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Web chat records each turn and which server may run each conversation, so a "
            "restart or a lost server ends a running answer as interrupted, with the part "
            "that was already written, instead of leaving it spinning or running hidden. "
            "Only one server runs a conversation at a time, and the stopped sandbox is "
            "verified gone before the conversation takes new input. With this on, a "
            "deploy ends running answers (the sandbox's process memory and any call in "
            "flight are lost, nothing is replayed) instead of pausing them. Needs a "
            "Postgres-backed instance; on DuckDB the switch does nothing. On by default; "
            "an instance that saved it off stays off. Off: a deploy pauses running answers "
            "as before. Takes effect for conversations started after the save."
        ),
    ),
    Switch(
        name="maintainer_ops",
        purpose="config",
        config_keys=("features", "maintainer_ops"),
        env_var="",
        kind="bool",
        default=False,
        effect="restart",
        category="product",
        editable=True,
        description=(
            "Operating numbers for the people who run the instance, readable without Admin: tables named agnes_ops_* "
            "(LLM spend and errors, session outcomes, tool and action counts, extraction runs, issue counts, people "
            "counts, analysed-conversation outcomes, the memory loop) in a seeded agnes-ops data package, granted to a "
            "seeded Maintainer group that starts with no members. Mostly totals per day, plus lists of the most "
            "recent calls, sessions and failures with opaque ids: no account id, e-mail, prompt, message, title, "
            "body or query-text column. On an instance with one active person a day's numbers "
            "are that person's numbers, and text labels pass a short identifier-like filter, some of them reported by "
            "clients. Turning it off blocks queries at once, admins included, but does not stop the ops export, which "
            "reads the same views server-side under its own switch; the tables are unregistered only after "
            "the next restart. Turning it on needs a restart, because the package, group and grant are seeded at "
            "startup. Requires a Postgres-backed instance; on DuckDB the switch does nothing. The package and group "
            "a previous run seeded stay and grant nothing while it is off."
        ),
    ),
    Switch(
        name="onboarding",
        purpose="kill",
        config_keys=("features", "onboarding_enabled"),
        env_var="AGNES_ONBOARDING_ENABLED",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The unattended ANALYST onboarding layer: the three guided coach-mark "
            "tours (the welcome walkthrough on /chat, the /agents and Connect cards) "
            "and the analyst checklist card in the rail foot, "
            "with its popover, its replay control and the profile menu's 'Start over "
            "onboarding' entry. The ADMIN setup chain is a different card and is not "
            "affected — an operator silencing the walkthrough keeps their own "
            "instance-setup progress. ON by default — this is a kill switch for an "
            "instance whose users already know the product, or one whose operator "
            "would rather introduce it their own way, not a new feature. Off gates "
            "UI only: /api/chat/journey keeps serving and keeps recording steps, so "
            "progress is intact and flipping it back on resumes each user exactly "
            "where they were. Deliberately NOT covered: the chat's own greeting and "
            "the empty-Stack question that recommends data packages, which answer a "
            "user's question rather than narrating over it."
        ),
    ),
    Switch(
        name="chat_pdf_conversion",
        purpose="kill",
        config_keys=("features", "chat_pdf_conversion"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fallback for a chat upload the agent cannot read: a Word, PowerPoint, OpenDocument or "
            "RTF file is rendered to a PDF by a background job, stored next to the original, and its "
            "text reaches the agent in a following message. The original is never changed and a "
            "document whose markup is over the size limit is refused, not converted. Requires a "
            "Postgres-backed instance and LibreOffice in the image. Off: an unreadable upload gets "
            "the plain note that the document could not be read."
        ),
    ),
    Switch(
        name="chat_stream_block_sealing",
        purpose="kill",
        config_keys=("features", "chat_stream_block_sealing"),
        # No environment override: a NEW knob is changed by an admin on the
        # running instance (CLAUDE.md → "New configuration values"), so the
        # overlay and instance.yaml are its only sources. The resolver and
        # the /admin flag list both skip an empty name.
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "How the web chat paints a streaming answer. ON (the default): a "
            "markdown block that has closed — block structure ends at a blank "
            "line outside a code fence — is rendered once and kept, and each "
            "tick re-renders only the open tail, so a long answer costs linear "
            "parse work and the finished part of the bubble is never rebuilt. "
            "OFF: the pre-existing painter, which hands the whole accumulated "
            "answer to the markdown renderer on every tick and replaces every "
            "node of the bubble — quadratic in the answer's length, kept as a "
            "kill switch in case a streamed answer renders wrongly under "
            "sealing. Both paths go through the same sanitizing renderer and "
            "the finished bubble is always repainted whole at the end of the "
            "turn, so the switch changes WHEN a block is painted, never what. "
            "The /chat route stamps the value on the page, so a flip reaches "
            "every chat opened after the save without a restart; a tab that is "
            "already open keeps the painter it loaded with until it reloads. "
            "Its test is web/src/features/chat/AnswerMarkdown.test.tsx."
        ),
    ),
    Switch(
        name="web_journey_metrics",
        purpose="kill",
        config_keys=("features", "web_journey_metrics"),
        # No environment override — same rule as its neighbour above: a new
        # knob is changed by an admin on the running instance, so the overlay
        # and instance.yaml are its only sources.
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Whether the web chat measures four client-side journeys — "
            "chat_load, chat_new, chat_open, chat_first_token — and posts "
            "their timings (duration, long-task count/time, layout shift; no "
            "content, no user id) to POST /api/telemetry/web-journeys. ON by "
            "default. The /chat route stamps the effective value on the page "
            "as data-web-journey-metrics, gated by BOTH this switch and the "
            "app-state backend being Postgres (the ingest route and its "
            "storage are PG-only, A3), so the JS sends nothing on a DuckDB "
            "instance even with the switch on. Off hides the client-side "
            "measurement only; an admin already reads the aggregated p50/p75/"
            "p95 at GET /api/admin/telemetry/web-journeys "
            "(`agnes admin telemetry web-journeys`). A flip reaches every "
            "chat opened after the save without a restart; a tab already open "
            "keeps the value it loaded with until it reloads."
        ),
    ),
    Switch(
        name="guardrails",
        purpose="kill",
        config_keys=("guardrails", "enabled"),
        env_var="AGNES_GUARDRAILS_ENABLED",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description="Flea-market upload LLM security-review pipeline. Grandfathered on by default.",
    ),
    Switch(
        name="chat_approvals",
        purpose="kill",
        config_keys=("chat", "approvals_enabled"),
        env_var="AGNES_CHAT_APPROVALS_ENABLED",
        kind="bool",
        default=True,
        effect="restart",
        category="product",
        editable=True,
        runtime_view="approvals_enabled",
        description=(
            "Interactive approval prompts for ask-flagged chat tool calls. Off makes the "
            "sandbox gate deny instantly instead of waiting for a human."
        ),
    ),
    Switch(
        name="chat",
        purpose="config",
        config_keys=("chat", "enabled"),
        env_var="AGNES_CHAT_ENABLED",
        kind="bool",
        default=False,
        effect="restart",
        category="product",
        editable=True,
        runtime_view="enabled",
        description="Cloud-hosted chat (sandboxed agent sessions). New feature — off by default.",
    ),
    Switch(
        name="chat_provider",
        purpose="config",
        config_keys=("chat", "provider"),
        env_var="AGNES_CHAT_PROVIDER",
        kind="select",
        options=("docker", "kai-agent"),
        default="kai-agent",
        effect="restart",
        category="product",
        editable=True,
        runtime_view="provider",
        description=(
            "Which engine runs web/Slack chat sessions: `kai-agent` (the embedded kai-agent "
            "turn engine, the default — see docs/cloud-chat.md) or `docker` (self-hosted "
            "container per session). Resolved by `load_chat_config` "
            "(env > instance.yaml > default) at boot, not through `switch_value` — hence "
            "`runtime_view`. Editable because the whole `chat` section is (a raw section edit "
            "could always write it); the real guards sit elsewhere: every provider rides "
            "deployment-provisioned backing (kai-agent sidecar + KAI_HOST_JWT_SECRET, or the "
            "apps-runner sidecar), and app/main.py's boot gates refuse a provider "
            "whose backing is absent, loudly, at the restart the save already requires. Pin "
            "it in infrastructure via the customer-instance module's per-VM `chat_provider` "
            "(AGNES_CHAT_PROVIDER) so a fresh data disk boots into the right engine."
        ),
    ),
    Switch(
        name="chat_broker_admin_reads",
        purpose="config",
        config_keys=("chat", "broker_admin_reads"),
        env_var="AGNES_CHAT_BROKER_ADMIN_READS",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Permanent setting, the security posture an admin picks per instance. "
            "Replay read-only (GET/HEAD) admin API routes through the chat secret broker "
            "(`agnes admin list-users`/`list-tables`/… inside a chat sandbox). The replay "
            "runs under the session user's own identity and the route's live `require_admin` "
            "still decides — non-admin users and agent principals get 403 regardless. Admin "
            "MUTATIONS are always refused from sandboxes, independent of this switch. Read "
            "live per request by `app/api/broker.py` (no restart needed), unlike the other "
            "chat.* switches that resolve through `load_chat_config` at boot."
        ),
    ),
    Switch(
        name="chat_foundation_mcp_enabled",
        purpose="kill",
        config_keys=("chat", "foundation_mcp_enabled"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Lets the docker chat sandbox reach the HTTP foundation MCP tools "
            "(`whoami` and the rest) as server `agnes-foundation`. Off: new sessions get "
            "no `foundation_mcp` ticket and no `agnes-foundation` server, and "
            "`POST /api/broker/agnes-foundation` answers 404 `foundation_mcp_disabled` "
            "for sessions already running. The stdio `agnes` server is unaffected. Read "
            "live by the broker per request and by the chat manager at each session spawn "
            "— no restart needed."
        ),
    ),
    Switch(
        name="session_analysis",
        purpose="config",
        config_keys=("session_analysis", "enabled"),
        env_var="AGNES_SESSION_ANALYSIS_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "On-instance conversation facet extraction (/admin/session-analysis). "
            "Costs one LLM call per conversation — off by default."
        ),
    ),
    Switch(
        name="session_sensitivity",
        purpose="rollout",
        introduced="2026-11-10",
        issue=7110,
        config_keys=("session_analysis", "sensitivity", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Session sensitivity. On: the instance's provider (built-in, or an HTTP provider the organization runs) "
            "rates every analyst session and chat. Until a session is rated, other people read nothing of it; a "
            "normal one they read up to the rated part; a restrict or erase one only a super admin reads. An erase "
            "one is erased after it ends and a hold. Needs `session_analysis` on and the Postgres backend. Off: "
            "everything reads as before; stored ratings stay and an erase already due still runs."
        ),
    ),
    Switch(
        name="session_analysis_clustering",
        purpose="kill",
        config_keys=("session_analysis", "clustering", "enabled"),
        env_var="AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Leaf-topic clustering over the facets above (the Topics section of "
            "/admin/session-analysis). On by default whenever `session_analysis` is on. "
            "Requires the `agnes[embeddings]` extra, which the standard image ships, for the "
            "embedding model and scikit-learn; without it every job skips and the page says so. "
            "It makes no LLM calls of its own."
        ),
    ),
    Switch(
        name="session_analysis_hierarchy",
        purpose="rollout",
        issue=4330,
        introduced="2026-10-21",
        config_keys=("session_analysis", "hierarchy", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Conversation Theme, Category and Topic hierarchy on /admin/session-analysis: "
            "the taxonomy table with each node's health and 4-week success trend, what changed, "
            "a drill-through panel with rename, move, merge and retire, and the Theme, Topic and "
            "text search filters on the Conversations tab (the `q`, `theme`, `topic` parameters "
            "of /facets and `trend` of /taxonomy). Off: the page keeps its Themes, Categories and "
            "Topics tables, those parameters and every /taxonomy route except /taxonomy/findings "
            "(the tree, nodes, events, health, the edits and rebuilds) answer 404, so `agnes admin "
            "session-analysis taxonomy` and the `admin_session_taxonomy` tool refuse too. Needs "
            "`session_analysis` on. Postgres-only. Read on every request."
        ),
    ),
    Switch(
        name="session_analysis_snapshots",
        purpose="rollout",
        issue=4330,
        introduced="2026-11-18",
        config_keys=("session_analysis", "snapshots", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Saved session analysis snapshots on /admin/session-analysis: an admin takes a dated "
            "snapshot of adoption (conversations and people) and success by Conversation Theme, "
            "since launch and over the last four weeks, optionally back-dated, then lists, compares "
            "and exports them as Markdown or CSV (`/api/admin/session-analysis/snapshots`, `agnes "
            "admin session-analysis snapshots`). Snapshots hold counts only. Off: those routes answer "
            "404 and the page hides the snapshots. The success history since launch "
            "(`/history`) and the trend ranges are not gated. Needs `session_analysis` on. "
            "Postgres-only. Read on every request."
        ),
    ),
    Switch(
        name="session_analysis_failure_issues",
        purpose="rollout",
        introduced="2026-10-14",
        config_keys=("session_analysis", "failure_issues", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Files recurring platform failures (Agnes's own error codes, such as an approval nobody "
            "could answer or a link to an internal host) and tool failures found by session "
            "analysis as issue reports (/admin/issues), mirrored to the support tracker when one is "
            "configured. One report per code or tool, each conversation in one report only, with "
            "later failing conversations added as comments. Capability gaps are not filed. Needs "
            "`session_analysis` on. Postgres-only. Makes no LLM calls. Off by default."
        ),
    ),
    Switch(
        name="agent_instruction_proposals",
        purpose="rollout",
        issue=4330,
        introduced="2026-10-26",
        config_keys=("features", "agent_instruction_proposals"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agent findings: the daily Topic Findings job also flags a named agent whose conversations succeed "
            "well below the rest of the instance on the same Conversation Topics, and records whether the finding "
            "qualifies for an Instruction Proposal (failures across Topics, at least three people with none above "
            "a third, no open knowledge or skill proposal on the same conversations, instructions the loop can "
            "edit). Admins see them on the Improvement page beside Topic Findings. A finding changes nothing by "
            "itself; nothing is drafted yet. Needs `session_analysis` on. Postgres-only. Makes no "
            "LLM calls. Off by default."
        ),
    ),
    Switch(
        name="review_status_column",
        purpose="rollout",
        issue=5706,
        introduced="2026-10-27",
        default_on_since="2026-11-04",
        config_keys=("features", "review_status_column"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Review list worked out for the viewer: each waiting proposal shows one Status, the next step "
            "for the person looking with the check result as a second line, and Waiting lists what that "
            "person can decide now first. Applied and Rejected show who decided, when and the note, newest "
            "decision first. Semantic-layer proposals are titled by metric and field and show the edit as "
            "a before and after. Off: separate Check and Next step columns, newest first, as before."
        ),
    ),
    Switch(
        name="session_analysis_skill_proposals",
        purpose="config",
        config_keys=("session_analysis", "skill_proposals", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Skill proposals: after each Topic Findings run, the drafter decides for every open low-success "
            "Topic Finding whether its failures are procedural (how to do something) and, when they are, "
            "drafts a skill proposal for an admin to review on the Improvement page. A skill proposal is "
            "never applied in this release. Needs `session_analysis` on. Postgres-only. "
            "One LLM call per finding, to the instance's configured provider. Off by default. A permanent "
            "admin choice, because it spends on every finding."
        ),
    ),
    Switch(
        name="session_analysis_skill_apply",
        purpose="config",
        config_keys=("session_analysis", "skill_proposals", "apply"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Skill checks and apply: skill proposals join the memory check queue, where each is run on the "
            "default agent with and without the drafted skill, inside the daily check budget and after memory "
            "proposals. An admin can then approve one: a new skill is published to the Store as an organisation "
            "skill and installed for the groups the admin picks, an update to a Store skill becomes a pending "
            "Store version, and an update to a curated-marketplace skill is handed to its maintainers. Never "
            "applied automatically. Needs `session_analysis_skill_proposals` and corporate memory checks. "
            "Postgres-only. Off by default. A permanent admin choice, because an approval publishes to the Store."
        ),
    ),
    Switch(
        name="corporate_memory_v2",
        purpose="rollout",
        introduced="2026-10-02",
        config_keys=("corporate_memory_v2", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The rebuilt corporate memory. Session analysis records what users teach, "
            "correct or find missing as memory signals (GET /api/memory/signals). Adds one "
            "LLM call per lesson found, not per conversation. Needs `session_analysis` on. "
            "Postgres-only. While off, no corporate memory is delivered."
        ),
    ),
    Switch(
        name="company_decisions",
        purpose="rollout",
        introduced="2026-10-14",
        config_keys=("company_decisions", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The company decision log: binding decisions recorded by people with decision rights on a "
            "memory domain and delivered to agents as authority. Postgres-only. While off, the decision "
            "API answers 404 and its MCP tools are hidden."
        ),
    ),
    Switch(
        name="memory_trust_upstream_approval",
        purpose="config",
        config_keys=("corporate_memory_v2", "trust_upstream_approval"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Applies a create or update proposal that came from a note Keboola Kai already approved without a "
            "second person, when its memory check passes, it names one domain, has no conflict or directive "
            "finding and an organisation-wide audience. Inert until memory checks exist. Needs "
            "`corporate_memory_v2` on."
        ),
    ),
    Switch(
        name="memory_group_scoped_knowledge",
        purpose="rollout",
        issue=6527,
        introduced="2026-11-04",
        default_on_since="2026-11-18",
        config_keys=("features", "memory_group_scoped_knowledge"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Groups listed in `corporate_memory_v2.knowledge_groups` keep their own knowledge: a new proposal from "
            "someone in exactly one of them is scoped to that group and matched only against what that group can "
            "receive, and memory checks can run for it. An author in several listed groups waits for a person. An "
            "author in none stays organization-wide, and admins are told on the proposal and in Loop health. Off, or "
            "with no groups listed: proposals reach everyone their domains allow, as before. Needs "
            "`corporate_memory_v2` on. Read when a batch of signals starts."
        ),
    ),
    Switch(
        name="memory_team_hint_scope",
        purpose="rollout",
        issue=7101,
        introduced="2026-11-10",
        config_keys=("features", "memory_team_hint_scope"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A new proposal hinted as one team's knowledge reaches only the author's group when the author is in "
            "exactly one group that not everyone belongs to; in several, it waits for a person, and Review offers "
            "each group as a scope; in none, it reaches everyone as before. Evidence from someone outside that "
            "group makes it wait for a person; nothing widens on its own. Support from team-hinted evidence does not count "
            "toward automatically approving a proposal that reaches everyone. Review shows each proposal's audience hint "
            "and flags one reaching everyone on one person's evidence. When `corporate_memory_v2.knowledge_groups` "
            "lists groups, only those count, and while `memory_group_scoped_knowledge` is on that switch decides. "
            "Off: proposals reach everyone their domains allow, as before. Needs `corporate_memory_v2` on. Read "
            "when a batch of signals starts and on each Review request."
        ),
    ),
    Switch(
        name="memory_group_checks",
        purpose="rollout",
        issue=7596,
        introduced="2026-11-16",
        config_keys=("features", "memory_group_checks"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Memory checks run for a proposal or an applied item shared with one group, whichever group switches "
            "are on: the check reads what that group's members receive (items for everyone plus that group's), "
            "and nothing from other groups or anyone's personal notes. A group that was deleted or has no active "
            "members is never checked as everyone: the check ends with `audience_group_unavailable` and the "
            "proposal waits for a person (`group_unavailable`). Off: a group item is checked only while "
            "`memory_group_scoped_knowledge` or `memory_team_hint_scope` is on, as before. Read on every check "
            "and recheck."
        ),
    ),
    Switch(
        name="memory_keep_quoted_evidence",
        purpose="rollout",
        issue=7601,
        introduced="2026-11-16",
        config_keys=("features", "memory_keep_quoted_evidence"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "When a conversation is re-read and the new read does not find a lesson again, its proposal evidence "
            "stays live if the evidence's quote is still in the conversation word for word (ignoring spacing and "
            "case), and nothing is retired, reverted or rechecked on that basis; the audit log records "
            "`memory.evidence_kept`. Evidence whose words are gone is withdrawn as before. Loop health counts "
            "evidence kept and withdrawn by re-reads. Off: evidence a re-read does not find again is withdrawn. "
            "Needs `corporate_memory_v2` on. Read on each capture."
        ),
    ),
    Switch(
        name="memory_defined_term_guard",
        purpose="rollout",
        issue=3839,
        introduced="2026-11-04",
        default_on_since="2026-11-18",
        config_keys=("features", "memory_defined_term_guard"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Knowledge that names an agreed metric or glossary term waits for a person even under automatic approval, "
            "is not proposed to a domain shared with everyone, and also reaches Source gaps as a suggested change, "
            "routed to the metric's owner when there is one. Delivered memory tells the agent that definitions come "
            "first and to say when a team's rule differs. Off: it takes the normal memory path. Needs "
            "`corporate_memory_v2` on. Read when a batch of signals starts and when memory is delivered."
        ),
    ),
    Switch(
        name="memory_check_early_stop",
        purpose="rollout",
        issue=5924,
        introduced="2026-10-29",
        default_on_since="2026-11-18",
        config_keys=("corporate_memory_v2", "check_early_stop"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Stops a memory check as soon as the proposal can no longer be verified, for example when the "
            "runs with the proposal have all failed, or the runs without it have already passed, so the "
            "remaining runs and the neighbouring-item runs are not paid for. The proposal ends as unverified "
            "with the reason no lift, and the rates shown cover only the runs that happened. Needs "
            "`corporate_memory_v2` on. Off: every run of every check completes, as before."
        ),
    ),
    Switch(
        name="memory_settle_unproven",
        purpose="rollout",
        issue=3258,
        introduced="2026-10-29",
        config_keys=("corporate_memory_v2", "settle_unproven"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Settles memory proposals whose checks show no gain without a person, under `approval_policy: auto`. "
            "A new item the assistant already answers right without it closes as already known (rejected, with "
            "a system note and an audit row; the check evidence stays). When the answers fail with and without "
            "it, the checks are drafted again once and re-run; if they still fail, the proposal waits for a "
            "person as 'checks could not show this helps'. Off, or under `review`: every such proposal waits "
            "for a person, as before."
        ),
    ),
    Switch(
        name="memory_check_fair_scoring",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-10",
        config_keys=("corporate_memory_v2", "check_fair_scoring"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Makes a memory check's verdict mean what it says. Checks are drafted with a rule against questions "
            "that state their own answer, and a check whose question holds most of its answer is flagged. A "
            "neighbouring item's check fails a proposal only when it got worse by at least the margin and last "
            "passed cleanly with its own item; one that did not is left out and its item re-checked, and a "
            "proposal verified that way waits for the re-check to pass before automatic approval applies it. The "
            "proposal's own checks still fail on any drop. A waiting proposal whose only evidence was withdrawn "
            "says so and is never approved automatically; under `approval_policy: auto` it closes after 7 days "
            "without live evidence. Needs `corporate_memory_v2` on. Off: checks are drafted, scored and shown "
            "as before."
        ),
    ),
    Switch(
        name="memory_keep_unchanged_capture",
        purpose="rollout",
        issue=4330,
        introduced="2026-11-16",
        config_keys=("corporate_memory_v2", "keep_unchanged_capture"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "When session analysis reads a chat conversation again at the same signals prompt and the same point, "
            "for example after a facet prompt change re-extracts it, the lessons already captured are kept as they "
            "are: proposal evidence and what the improvement loop already used do not change. Uploaded and "
            "telemetry sessions, whose content can change without their end moving, are captured again as "
            "before. Personal notes are "
            "still proposed from the re-read, and capture on request still replaces the lessons. Needs "
            "`corporate_memory_v2` on. Off: the re-read replaces the lessons, proposal evidence keeps the old "
            "wording and lessons already used come back unused, as before."
        ),
    ),
    Switch(
        name="memory_proposal_merge",
        purpose="rollout",
        issue=3258,
        introduced="2026-10-21",
        default_on_since="2026-11-18",
        config_keys=("corporate_memory_v2", "proposal_merge"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Keeps one piece of knowledge in one memory proposal. When the improvement run finds new knowledge "
            "about the same task as an open proposal in the same domain and scope, such as a caveat to a "
            "recipe, a model check combines them into that proposal with the evidence of both instead of opening "
            "a second one. Reviewers can also merge two open proposals of one domain and scope, editing the "
            "combined statement; the other proposal closes as merged and never reaches anyone. Needs "
            "`corporate_memory_v2` on. Off: every piece of knowledge opens its own proposal, as before."
        ),
    ),
    Switch(
        name="memory_question_routing",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-16",
        config_keys=("corporate_memory_v2", "question_routing"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Asks the person most likely to know an Open Knowledge Question's answer, once a day: the owner of a "
            "metric the question names, then people who taught or corrected the assistant on the question's "
            "Conversation Topic, then the curators of its domain, then admins. The person gets an inbox item "
            "with Answer, Not me and Dismiss, and the question's look-alikes to mark as the same question "
            "(merged before the answer, so one answer closes them all) or different. At most three asks per "
            "person in seven days across inbox and chat, most-asked and oldest questions first, and never a "
            "question the sensitivity screen holds back; Not me passes the question to the next person, and an "
            "ask nobody settles expires after seven days. Asks go to the inbox only. A suggested domain that "
            "clears the confidence bar reaches its curators without an admin confirming it, until one of them "
            "says Not me; a person is asked one of two look-alikes and sees the other under it, and the admins' "
            "rolled-up open-questions notice leaves out asked questions and those look-alikes. An answer becomes "
            "a taught signal and goes through proposal, check and approval. Loop health counts asked, "
            "answered, not-me, dismissed and expired. Needs `corporate_memory_v2` on. Postgres-only. Makes no "
            "LLM calls. Off: nobody is asked and suggested domains wait for an admin as before."
        ),
    ),
    Switch(
        name="memory_business_owner_routing",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-18",
        config_keys=("corporate_memory_v2", "business_owner_routing"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Routes Open Knowledge Questions and memory proposals to the business owners of their Memory Domain. "
            "Question asks try a metric owner, then the domain's curators, then people who taught on the topic, "
            "then the domain's Decision Owners, then admins. A curator can ask the domain's Decision Owners to "
            "decide a question or a proposal, with a short reason; it becomes a Decision Request that the "
            "Decision Owners see first. Every owner gets an Owner digest of what waits on them, every "
            "`corporate_memory_v2.owner_digest_days` days (default 7): the item, how many people asked, since "
            "when and a link. Decision Owners see their domains' open questions on the Improvement page, and "
            "admins still see every question. Needs `corporate_memory_v2` on. Postgres-only. Makes no LLM calls. "
            "Off: asks, proposals and Decision Requests route as before and no digest is sent."
        ),
    ),
    Switch(
        name="memory_curator_routing",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-10",
        config_keys=("corporate_memory_v2", "curator_routing"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Routes Open Knowledge Questions and source gaps to the curators of their domain. A question or gap "
            "with no domain set gets a suggested one, from the source gaps found in the same conversations or "
            "from the wording of the domain and its knowledge; only admins see a suggestion, and the domain's "
            "curators see it once an admin confirms it, one by one or in bulk. Questions sort by how many "
            "people asked, then how many conversations, then how long they have waited; entries that state "
            "something is missing rather than ask move to a Not questions view. Similar questions and similar "
            "gaps are offered for merging as one cluster, and a merge keeps every count. Source gaps get "
            "Open, Resolved and Dismissed views, Resolve for a gap that needs a fix at the source, a domain an "
            "admin can set, and the questions each gap would answer. Needs `corporate_memory_v2` on. "
            "Postgres-only. Makes no LLM calls. Off: both pages behave as before."
        ),
    ),
    Switch(
        name="memory_question_offers",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-16",
        config_keys=("corporate_memory_v2", "question_offers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Offers an Open Knowledge Question to a person in web chat when their conversation is on the same "
            "topic, as a line under a finished answer: the question text only, with Answer and Not me. At most "
            "one offer per conversation and three asks per person in seven days, never in agent, API, "
            "scheduled, shared, channel or private conversations, and never a question the person asked, one "
            "outside their memory domains or one meant for a team they are not in. An answer becomes a taught "
            "signal and goes through proposal, check and approval; Not me stops that question for them. Each "
            "person can turn offers off in Settings, Memory. Loop health counts offers, answers and Not me. "
            "Needs `corporate_memory_v2` and `chat_user_memory` on, since the setting lives on the Memory page. Postgres-only. Makes no LLM calls. Off: no offers are made."
        ),
    ),
    Switch(
        name="memory_question_decide",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-18",
        config_keys=("corporate_memory_v2", "question_decide"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Lets an admin decide an Open Knowledge Question in place. Its panel names who asked, within what each "
            "asker's signals let the viewer see, with how many times and when each first and last asked. Draft "
            "asks Agnes for an answer and a suggested destination; the admin edits it and picks where it goes: a "
            "company memory item (through proposal, check and approval as before), a company decision recorded in "
            "their name that closes the question, or a definition note on an existing metric for semantic review. "
            "The people who asked are notified with their own wording: at once for a decision or a metric note, "
            "when the proposal is applied for a memory answer (never if it is rejected), and when a decision "
            "request closes the question. The Improvement Summary lists the questions closed, decisions made and "
            "company-wide knowledge approved in a period, as Markdown for release notes. Needs `corporate_memory_v2` on. Postgres-only. Draft makes one LLM "
            "call, priced per person, 20 an hour at most; nothing else does. Off: the panel and notifications "
            "behave as before."
        ),
    ),
    Switch(
        name="memory_impact_honest_numbers",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-10",
        config_keys=("corporate_memory_v2", "impact_honest_numbers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Honest numbers on Improvement → Health & impact. Items that reached a conversation counts the items "
            "behind the conversations an item reached, so the two agree. Success rates show only from 10 "
            "conversations on each side; below that the rows show counts. A Theme, Category or Topic whose "
            "conversations an item reached succeed at least 15 points less often than the ones it didn't is "
            "flagged, with its open Topic Findings and the items that reached it. Approvals and rejections are "
            "split into those a reviewer made and those made automatically. Needs `corporate_memory_v2` on. "
            "Off: the page shows the numbers as before. Read on every page load."
        ),
    ),
    Switch(
        name="memory_impact_interactive_only",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-16",
        config_keys=("corporate_memory_v2", "impact_interactive_only"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Health & impact and Conversation Taxonomy node impact count only conversations a person started that "
            "ran at least one turn, on both sides of the comparison of conversations an item reached with those "
            "it didn't. Scheduled, delegated, workflow and API runs and notification feeds are left out: they reach "
            "different items, or none, and succeed at different rates for reasons that have nothing to do with "
            "memory. Needs `corporate_memory_v2` on. Off: every conversation is counted, as before. Read on every "
            "page load."
        ),
    ),
    Switch(
        name="memory_use_judge",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-18",
        config_keys=("corporate_memory_v2", "use_judge"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Memory use judge: a super admin can price, and with confirm start, one paid run that asks the "
            "session analysis model, per chat conversation, whether each approved item that was loaded but not "
            "cited, or that may have been missed, applied to the task and was used in the final answer. It sends "
            "the facet task summary, the final answer (capped) and the item statements, never a full transcript "
            "or a private conversation, stops before any call that would pass the run's USD cap, writes nothing "
            "to memory and keeps only per-item counts in the job result. Needs `corporate_memory_v2` on. Off: "
            "`POST /api/memory/use-report/judge` answers 404 and a queued run refuses to start. Postgres only."
        ),
    ),
    Switch(
        name="memory_use_report",
        purpose="rollout",
        issue=3258,
        introduced="2026-11-18",
        config_keys=("corporate_memory_v2", "use_report"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Memory use report: `GET /api/memory/use-report` and `agnes admin memory use-report` count, per "
            "approved memory item, the conversations it was loaded into, searched for and cited in, the context it "
            "cost, and conversations where it may have applied but was neither loaded nor cited (candidates, not "
            "confirmed). Admin only; the cited, searched and candidate counts need transcript access. Needs "
            "`corporate_memory_v2` on. Off: the route answers 404. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="semantic_annotations",
        purpose="rollout",
        introduced="2026-10-09",
        config_keys=("semantic_layer", "annotations_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Semantic annotations: an admin's reviewed caveats and corrections to a semantic model a source owns, "
            "kept apart from the source's document and merged into every reader. Postgres-only."
        ),
    ),
    Switch(
        name="semantic_dataset_links",
        purpose="rollout",
        issue=7285,
        introduced="2026-11-12",
        config_keys=("semantic_layer", "dataset_links_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Dataset links: an admin links a semantic model dataset to a registered table when the automatic "
            "match fails, and datasets that stay unlinked are reported with a reason. The link is kept apart from "
            "the model's document, so it survives every sync. Off: the admin routes answer 409 feature_disabled "
            "and datasets resolve as before. Postgres-only."
        ),
    ),
    Switch(
        name="semantic_source_vault_token",
        purpose="rollout",
        issue=5762,
        introduced="2026-10-27",
        config_keys=("features", "semantic_source_vault_token_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Store the git credential of a private-repository semantic source in the secrets vault instead of "
            "naming a server environment variable: an admin pastes a token on the source (admin page or "
            "`agnes admin semantic source set-secret`), it is encrypted at rest and never shown again. On: the "
            "token is used for that source's clone ahead of `token_env`, and `PUT`/`DELETE "
            "/api/admin/semantic-sources/{id}/secret` and `secret_stored` on the source exist. Off: only "
            "`token_env` works, as before."
        ),
    ),
    Switch(
        name="data_apps",
        purpose="config",
        config_keys=("data_apps", "enabled"),
        env_var="AGNES_DATA_APPS_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=False,
        lock_reason=(
            "The flag itself is read per request, but the apps_runner sidecar sits behind "
            "the `apps` Compose profile — enabling it here would surface a feature whose "
            "backend is absent. Enable the profile and set AGNES_DATA_APPS_ENABLED together."
        ),
        description="Hosted user web apps (data apps). New feature — off by default.",
    ),
    Switch(
        name="data_app_discuss_chat",
        purpose="rollout",
        issue=5669,
        introduced="2026-10-26",
        config_keys=("features", "data_app_discuss_chat_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            '"Discuss in Agnes" on a data app\'s detail page (the header menu item and '
            "the matching data-app-discuss chat profile). Off by default: new agent "
            "behavior on an existing managed surface, staged before every instance gets it."
        ),
    ),
    Switch(
        name="data_app_labels",
        purpose="rollout",
        issue=6053,
        introduced="2026-10-30",
        config_keys=("features", "data_app_labels_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "My labels on apps: the private labels Artifacts have, on an app's row in the Artifacts "
            "list, over REST, the CLI and MCP. Needs a Postgres-backed instance. Off by default: "
            "staged before every instance gets it."
        ),
    ),
    Switch(
        name="data_app_trash",
        purpose="rollout",
        issue=6609,
        introduced="2026-11-06",
        config_keys=("features", "data_app_trash_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Move to trash for apps: an owner or admin can move an app to trash instead of deleting it, "
            "restore it, or delete it permanently, over the web, REST, the CLI and MCP. A trashed app is "
            "stopped, keeps its code and its slug stays reserved. Needs a Postgres-backed instance. "
            "Off by default: staged before every instance gets it."
        ),
    ),
    Switch(
        name="data_app_owner_alerts",
        purpose="rollout",
        issue=6610,
        introduced="2026-11-05",
        config_keys=("features", "data_app_owner_alerts_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Owner alerts for hosted apps: the owner of an app is told when a deploy succeeds or "
            "fails and when the app errors, on the Agnes bell, their own Telegram chat, Slack "
            "channels and signed webhooks. Needs a Postgres-backed instance. Off by default: "
            "staged before every instance gets it."
        ),
    ),
    Switch(
        name="unsaved_changes_guard",
        purpose="rollout",
        issue=6371,
        introduced="2026-11-03",
        config_keys=("features", "unsaved_changes_guard"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A dialog or side panel with something typed into it asks before Escape, a click outside "
            "or its close button throws the input away, and asks before the browser tab closes or "
            "reloads; Cancel, Save and the other buttons in its footer close it as before. Off: "
            "dialogs and side panels close at once. Form pages and builders ask before leaving "
            "either way."
        ),
    ),
    Switch(
        name="mutation_success_toast",
        purpose="rollout",
        issue=6532,
        introduced="2026-11-04",
        config_keys=("features", "mutation_success_toast"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An action whose success the page declares (saving or removing a session annotation, "
            "saving or deleting a saved session view, starting a cache warmup) confirms with a "
            "short success message. Off: those actions finish without a message, as before."
        ),
    ),
    Switch(
        name="new_version_notice",
        purpose="rollout",
        issue=6957,
        introduced="2026-11-09",
        config_keys=("features", "new_version_notice"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A browser tab left open across an upgrade says that a new version is live and offers "
            "Reload, so it stops running the previous version against the new server. Off: the "
            "tab keeps the version it loaded until the person reloads it."
        ),
    ),
    Switch(
        name="admin_apps_status_marks",
        purpose="rollout",
        issue=6534,
        introduced="2026-11-05",
        config_keys=("features", "admin_apps_status_marks"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Admin -> Apps shows an app's state with the shared status marks: deploying, sleeping, "
            "stopped and failed apps carry a mark and a running app stays unmarked. Off: the "
            "coloured state badges, as before."
        ),
    ),
    Switch(
        name="learned_check_results",
        purpose="rollout",
        issue=4475,
        introduced="2026-11-10",
        config_keys=("features", "learned_check_results"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Brain -> Learned shows each waiting proposal's check result in Review's words and offers "
            "Approve only on verified ones; the rest open in Review or are rejected. Review stops leading "
            "with Approve on proposals whose checks failed, found no clear gain, wait for the check budget "
            "or have not run. Needs review counts every waiting memory proposal, and both pages say "
            "Verified and Reaches. Off: one-click Approve on every waiting proposal, as before."
        ),
    ),
    Switch(
        name="data_apps_allow_same_origin",
        purpose="config",
        config_keys=("data_apps", "allow_same_origin"),
        env_var="AGNES_DATA_APPS_ALLOW_SAME_ORIGIN",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=False,
        lock_reason=(
            "Deliberate security lock: serving hosted apps on the main origin hands every "
            "app's user-authored JS the viewer's own session (a same-origin read of /api "
            "that no response header can close). Accepting that is a deployment decision — "
            "set it in instance.yaml or AGNES_DATA_APPS_ALLOW_SAME_ORIGIN, next to the "
            "subdomain_base alternative that avoids it — not a live panel toggle. Its "
            "section is locked regardless (see data_apps)."
        ),
        description=(
            "Serve hosted data apps on the MAIN origin (same origin as the Agnes /api) for "
            "ALL apps and callers. Off by default: a hosted app's JS then shares the "
            "viewer's session and can read /api, so the supported isolation is "
            "data_apps.subdomain_base (per-app origins); requests arriving on a data-app "
            "subdomain are always served, and the in-chat preview works without this flag "
            "via its per-app data-app-preview:<slug> token. Turn on only when every app "
            "author is trusted with every viewer's session — see "
            "docs/architecture.md#hosted-data-apps."
        ),
    ),
    Switch(
        name="artifacts",
        purpose="config",
        config_keys=("artifacts", "enabled"),
        env_var="AGNES_ARTIFACTS_ENABLED",
        kind="bool",
        default=False,
        effect="restart",
        category="product",
        editable=False,
        lock_reason=(
            "Artifacts need a dedicated reader host (`artifacts.host`, a DNS name "
            "under the instance's wildcard) and an object store: an S3-compatible or GCS "
            "bucket (`artifacts.object_store.bucket`) or a local directory "
            "(`artifacts.object_store.backend: local`); flipping the flag without them "
            "fails startup. Configure both in instance.yaml and restart."
        ),
        description=(
            "Artifacts: self-contained HTML/Markdown documents published at a stable "
            "link on a dedicated host, with versions, comments, Reader/Commenter/Editor roles "
            "and design systems. Off by default."
        ),
    ),
    Switch(
        name="library_show_unverified_trust",
        purpose="config",
        config_keys=("library", "show_unverified_trust"),
        env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Show the 'Community' trust marker for unverified Store items in the Library, so "
            "all three provenance levels (Organization / Verified / Community) are stated "
            "positively and no row is left silently unlabelled. Set false for the older silent "
            "reading, where an unverified item is marked by the ABSENCE of a marker."
        ),
    ),
    Switch(
        name="library_auto_share_admin_uploads",
        purpose="config",
        config_keys=("library", "auto_share_admin_uploads"),
        env_var="AGNES_LIBRARY_AUTO_SHARE_ADMIN_UPLOADS",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Auto-share collections an admin creates in the Library to the Everyone group, so "
            "admin uploads are workspace-visible without a manual share step. Writes an ordinary "
            "Everyone grant — revocable per collection in the share dialog. Off by default so an "
            "upgrade never changes who sees data; scope is the Library/API creation path only "
            "(analyst uploads and chat file drops stay private)."
        ),
    ),
    Switch(
        name="rail_library_bands",
        purpose="config",
        config_keys=("library", "rail_bands"),
        env_var="AGNES_RAIL_LIBRARY_BANDS",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Show the Marketplace, Data Packages and Memory rows as siblings of Library in "
            "the rail. Off by default: the three sections stay reachable at "
            "/library?scope=available, ?section=data_package and ?section=memory_domain, and "
            "the Library row itself highlights for all three while their own rows are hidden. "
            "Turn on for an instance whose analysts don't already know those query strings."
        ),
    ),
    Switch(
        name="named_browse_destinations",
        purpose="rollout",
        introduced="2026-09-23",
        config_keys=("instance", "named_browse_destinations"),
        env_var="AGNES_NAMED_BROWSE_DESTINATIONS",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Named browse destinations instead of a single Library: the rail draws Marketplace, "
            "Data Packages and Memory as their own pages (not Library bands), Library narrows to "
            "files and apps, and Activity center joins the rail. Off by default: the rail and "
            "/library render exactly as they do today. Takes precedence over `rail_library_bands` "
            "when both are on, since the three band rows would otherwise duplicate the named pages."
        ),
    ),
    Switch(
        name="nav_style",
        purpose="config",
        config_keys=("instance", "nav_style"),
        env_var="AGNES_NAV_STYLE",
        kind="select",
        options=("rail", "topbar"),
        default="rail",
        effect="live",
        category="product",
        editable=True,
        on_invalid="default",
        description=(
            "Where the navigation sits. `rail` (default) is the left column; `topbar` lays "
            "the SAME destinations across the top as a 56px bar — one presentation of one "
            "navigation, not a second chrome: template, markup and scripts are shared, and a "
            "guard test fails if a rail zone has no declared placement in the bar. In the bar, "
            "Chats, Agents and the connect link fold behind a \u2026 menu and the setup progress "
            "collapses to its ring; below 1024px the rail's mobile behaviour applies either "
            "way. A separate axis from the retired `ui_layout`, which stays inert."
        ),
    ),
    Switch(
        name="stack_auto_membership",
        purpose="config",
        config_keys=("features", "stack_auto_membership"),
        env_var="AGNES_STACK_AUTO_MEMBERSHIP",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Stack membership mode. On (auto-membership, the default since Wave 0, 2026-08 — "
            "`experience` is always `redesign` now): every granted resource is in the stack "
            "immediately; subscribe/unsubscribe only control the local copy. Off (classic — "
            "still a fully-supported explicit opt-out, and it always wins over the default): "
            "membership is the subscribe model — required plus subscribed grants — with the "
            "grant-downgrade subscription fan-out, exactly the pre-redesign behavior. "
            "Read per request, so subscriptions are interpreted, never rewritten. "
            "Set in instance.yaml it is cached per process: with role-split or several Uvicorn "
            "workers, saving it here reaches only the process that served the save — restart to "
            "flip the whole deployment, or set AGNES_STACK_AUTO_MEMBERSHIP, which is read fresh. "
            "That matters more here than for a cosmetic switch, because this one gates which "
            "data a user can reach."
        ),
    ),
    Switch(
        name="mcp_query_param_token",
        purpose="config",
        config_keys=("mcp", "allow_query_param_token"),
        env_var="AGNES_MCP_ALLOW_QUERY_PARAM_TOKEN",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Accept the MCP bearer token as a ?token= query param on SSE GET, for clients "
            "that cannot set headers. OFF by default since an audit follow-up (was "
            "grandfathered on) — the token lands in every request log when used (CWE-598), "
            "plus browser history and proxy access logs. Turn this on only for a documented "
            "client that genuinely cannot send the Authorization header; every connection "
            "snippet Agnes hands out (/mcp-connect) is header-based already."
        ),
    ),
    Switch(
        name="mcp_refresh_reuse_ends_grant",
        purpose="config",
        config_keys=("mcp", "refresh_reuse_ends_grant"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "What happens when an AI tool connected over MCP presents a refresh token it already exchanged "
            "for a new one, more than a minute after the exchange: a sign that the token was copied, or of a "
            "tool that keeps an old token. The attempt is always refused and recorded in the audit log as "
            "mcp_oauth.refresh_reuse. On: it also disconnects that tool for that person, who signs the tool "
            "in again. Off: nothing else changes. Tools that run several sessions on one sign-in can "
            "present old tokens in normal use, so read the audit log before turning this on. Requires a "
            "Postgres-backed instance; on DuckDB reuse is neither recorded nor acted on."
        ),
    ),
    Switch(
        name="kai_broker_mcp_enabled",
        purpose="config",
        config_keys=("kai", "broker_mcp_enabled"),
        env_var="KAI_BROKER_MCP_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=False,
        lock_reason=(
            "Only meaningful on an instance that embeds the kai-agent turn engine, which is "
            "itself gated on the KAI_HOST_JWT_SECRET deployment secret — so the dependency this "
            "switch rides on is not something the admin UI can satisfy."
        ),
        description=(
            "Let the embedded kai-agent engine's sandbox reach this instance's own MCP server, by "
            "issuing the `kai_mcp` ticket scope alongside the `llm` one. Off by default: the engine "
            "then registers no host MCP server and runs on its built-in tools only. Turning it on "
            "gives the agent the caller's own tool surface — the tools that caller could invoke "
            "themselves, under their own stack and grants, never an admin's."
        ),
    ),
    Switch(
        name="mcp_source_url_strict",
        purpose="config",
        config_keys=("mcp", "source_url_strict"),
        env_var="AGNES_MCP_SOURCE_URL_STRICT",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Hold a registered MCP source's own url to the same bar as its OAuth endpoints: "
            "https to a public address. Off by default, which is not unguarded — the baseline "
            "always refuses link-local / metadata / multicast / reserved addresses and cleartext "
            "http to a public one. What the default permits is a source on an INTERNAL address "
            "(an organization's own tool server, a developer's localhost), because those are "
            "ordinary deployments. Turn on for instances that only ever talk to third-party MCP "
            "services; it makes an intranet source unconfigurable, which is why it is opt-in."
        ),
    ),
    Switch(
        name="mcp_session_pool",
        purpose="kill",
        config_keys=("mcp", "session_pool"),
        env_var="AGNES_MCP_SESSION_POOL",
        kind="bool",
        default=True,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Keep a stdio MCP server's process warm between tool calls instead of starting "
            "one per call (~6 s of upstream import time each). Read per call, so a save "
            "applies to the next tool call; sessions already warm age out on their own. Turn "
            "off to go back to a process per call — the debugging shape, and the answer for "
            "an upstream that cannot survive being reused. Only stdio sources are affected; "
            "http/sse have no spawn to amortize."
        ),
    ),
    Switch(
        name="keboola_token_header",
        purpose="config",
        config_keys=("auth", "keboola", "allow_token_header"),
        env_var="AGNES_KEBOOLA_ALLOW_TOKEN_HEADER",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Accept a Keboola Storage API token in the X-StorageApi-Token header as API "
            "authentication. The token is verified against the configured stack per request "
            "(60s cache), must be a master token for the bound project (on a wildcard "
            "multi-project instance — project_id '*'/unset with multi_project_mode "
            "select/auto — for ANY project on the stack), and maps only to an "
            "EXISTING user — it never provisions accounts. Off by default: a plain Storage "
            "token carries no interactive factor, so enabling this bypasses any MFA/SSO the "
            "organization enforces on web logins. It also grants that user's full Agnes "
            "authority (PAT-equivalent): if the mapped user is an admin, admin mutation "
            "endpoints are reachable with the token — the narrowing is on the data-read "
            "surface (credential_surface='stack'), not the admin gate. Credential-minting "
            "endpoints (PAT/MCP/agent/data-app) are blocked regardless."
        ),
    ),
    Switch(
        name="keboola_multi_project_mode",
        purpose="config",
        config_keys=("auth", "keboola", "multi_project_mode"),
        env_var="AGNES_KEBOOLA_MULTI_PROJECT_MODE",
        kind="select",
        options=("disabled", "select", "auto"),
        default="disabled",
        effect="live",
        category="operations",
        editable=True,
        description=(
            "What a Keboola OAuth sign-in does with the OTHER projects the user can reach. "
            "'disabled' (default): the original single-project behavior — the login is gated "
            "on auth.keboola.project_id and nothing is provisioned (a 'single' value from "
            "older configs falls back here, same behavior). 'select': Agnes discovers the "
            "user's projects at login (introspect on the OAuth host, narrowed by "
            "allowed_roles) and stores the list for a user-driven import via "
            "/api/auth/keboola/projects. 'auto': trusted auto-provisioning — every allowed "
            "project is connected on each login (project-scoped PAT minted and vaulted, "
            "source connection + chat tools created, kbc-<project>-<role> group membership "
            "synced, semantic layer refreshed where the token is a master token). With "
            "auth.keboola.project_id set to '*' (or unset) the login gate itself widens to "
            "'any project the introspect lists with an allowed role'; a concrete project_id "
            "keeps the single-project gate and narrows discovery to that project. NOTE: on "
            "such a wildcard instance the widening applies to BOTH active modes (select and "
            "auto) and — when allow_token_header is also on — to X-StorageApi-Token API auth "
            "too: an existing user's master token from any project on the stack "
            "authenticates. CAUTION: a Keboola role is per-project and every user is admin "
            "of their own project, so on a shared multi-tenant stack the wildcard admits ANY "
            "user of the stack regardless of allowed_roles (which narrows projects, not "
            "organizations) — reserve the wildcard for dedicated single-organization stacks "
            "and pin a concrete project_id on shared ones."
        ),
    ),
    Switch(
        name="sso_group_sync",
        purpose="config",
        config_keys=("auth", "sso", "group_sync_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Mirror the signed-in user's Entra ID group memberships (Microsoft Graph "
            "GET /me/transitiveMemberOf/microsoft.graph.group) into user_group_members "
            "(source='microsoft_sync', groups keyed entra:<object-id>) on every sign-in "
            "through the external SSO provider's Microsoft Entra ID preset. Separate from "
            "microsoft_group_sync because the SSO tenant is usually a different "
            "organization than the microsoft provider's tenant, with its own admin consent. "
            "Off by default: turning it on adds the delegated Graph permission "
            "GroupMember.Read.All to the scope requested at /auth/sso/login on the next "
            "sign-in, no restart. The customer's Entra admin must add that permission to "
            "the app registration and grant admin consent first, or Entra refuses the "
            "sign-in (see docs/auth-sso-entra.md). A Graph error or an empty result leaves "
            "existing memberships untouched. AGNES_MICROSOFT_GROUP_PREFIX does not apply "
            "to this path. No effect on the Okta and generic OIDC presets."
        ),
    ),
    Switch(
        name="microsoft_group_sync",
        purpose="config",
        config_keys=("auth", "microsoft", "group_sync_enabled"),
        env_var="AGNES_MICROSOFT_GROUP_SYNC_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Mirror the signed-in user's Entra ID group memberships (Microsoft Graph "
            "GET /me/transitiveMemberOf/microsoft.graph.group) into user_group_members "
            "(source='microsoft_sync') on every "
            "Microsoft sign-in — the same mechanism auth.keboola.* uses for Keboola, and "
            "google_sync uses for Google Workspace. Off by default: turning it on for the "
            "first time also widens the OAuth consent scope requested at "
            "/auth/microsoft/login to include the delegated Graph permission "
            "GroupMember.Read.All, which needs its own admin consent grant in the Entra "
            "app registration (see docs/auth-microsoft-oauth.md) — the scope change only "
            "takes effect after a restart, so flip this AND grant consent AND restart "
            "before relying on it; the sync gate itself (whether apply_user_groups makes "
            "the Graph call at all) is read live, so a stale token scope degrades to a "
            "logged, fail-soft no-op rather than a login failure. AGNES_MICROSOFT_GROUP_PREFIX "
            "(env-only, no instance.yaml key — mirrors AGNES_GOOGLE_GROUP_PREFIX) narrows "
            "which fetched groups are mirrored/allowed to sign in."
        ),
    ),
    Switch(
        name="mcp_source_url_runtime_enforce",
        purpose="kill",
        config_keys=("mcp", "source_url_runtime_enforce"),
        env_var="AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE",
        kind="bool",
        default=True,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Enforce the DNS-free half of the MCP source url policy (scheme + "
            "literal-IP checks) every time Agnes dials an http/sse MCP source with a "
            "credential — tool calls, scheduled materialize, admin introspection and "
            "an analyst's own connection test — not only when a source is configured. "
            "On by default. A source whose url the policy refuses (a "
            "link-local, reserved or unspecified literal IP, cleartext http to a "
            "public literal IP, a non-http(s) scheme) fails at call time before any "
            "credential is resolved; private, loopback and hostname urls are not "
            "affected. Every such row is listed as `would_refuse` in the "
            "`url_policy_verdict` column of the admin MCP source list (GET "
            "/api/admin/mcp-sources or `agnes admin mcp source list`) and logged as a "
            "WARNING at startup. Fix its url; turning this off restores the "
            "unenforced behaviour."
        ),
    ),
    Switch(
        name="mcp_connector_ui",
        purpose="config",
        config_keys=("mcp", "connector_ui_enabled"),
        env_var="AGNES_MCP_CONNECTOR_UI_ENABLED",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "User-facing MCP connector surface: the /me/ai-connector and /mcp-connect "
            "install-instruction pages, the MCP tab of /home#connect, and their nav / "
            "command-palette entries. On by default (current behavior unchanged). Turn off on a "
            "VPN/intranet-only instance where cloud-side MCP clients (e.g. a hosted connector "
            "resolved from outside the network) can never reach the endpoint — so users are not "
            "shown a setup path that cannot work for them. This hides UI ONLY: the MCP protocol "
            "endpoints (/api/mcp/http, /api/mcp/sse) keep serving in-network clients regardless "
            "of this switch."
        ),
    ),
    Switch(
        name="metric_governance",
        purpose="rollout",
        introduced="2026-10-10",
        config_keys=("features", "metric_governance_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Metric governance: metric approvals and owners, the Metrics catalog "
            "(/metric-catalog), and verified numbers from metrics in Artifacts "
            "and certified queries (plus the requests that will join them). Off by "
            "default. Off: /metric-catalog answers 404, /api/metric-approvals/* and "
            "/api/admin/metric-owners/* answer 404 feature_disabled, metric "
            "responses carry no approval block, /api/certified-queries* and "
            "/api/admin/certified-quer* answer 404 feature_disabled, publishing a "
            "metric or certified query entry in an Artifact's queries.json is "
            "refused and existing ones are served as unverified, and the All metrics tab of /semantic-layer works as before."
        ),
    ),
    Switch(
        name="certified_query_mcp_inputs",
        purpose="rollout",
        issue=7175,
        introduced="2026-11-19",
        config_keys=("features", "certified_query_mcp_inputs"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A certified query may declare `inputs`: calls to read-only passthrough tools of MCP sources with "
            "per-person sign-in, each written like an Artifact fetch, whose rows the query's SQL reads by the "
            "input's name. Inputs are stored, validated as the editing person and part of the definition hash. "
            "Certifying calls each input as the query owner and the daily check as the reference owner, with "
            "that person's own sign-in; a failed, throttled, capped or incomplete input fails the run with an "
            "`input_*` code. A query with inputs is in the daily sweep even when no artifact uses it. "
            "Off: creating or editing a query with inputs, and certifying one, answers `422 feature_disabled`, "
            "and its daily check records `error` with reason `feature_disabled`. "
            "Needs `metric_governance` on."
        ),
    ),
    Switch(
        name="agent_profiles",
        purpose="kill",
        config_keys=("agent_profiles", "enabled"),
        env_var="AGNES_AGENT_PROFILES_ENABLED",
        kind="bool",
        default=True,
        effect="restart",
        category="product",
        editable=False,
        lock_reason=(
            "Deliberately env-var-only kill switch — no runtime-toggle use case identified. "
            "Flip via AGNES_AGENT_PROFILES_ENABLED (or the static instance.yaml) and restart."
        ),
        description=(
            "Agent profiles surface — /agents builder, /api/v1/agents* management + "
            "runtime API, `agnes agent`/`agnes chat` CLI. Grandfathered on by default; "
            "an instance opts out via AGNES_AGENT_PROFILES_ENABLED=0."
        ),
    ),
    Switch(
        name="agent_inbound_triggers",
        purpose="config",
        config_keys=("agents", "inbound_triggers", "enabled"),
        env_var="AGNES_AGENT_INBOUND_TRIGGERS_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=False,
        lock_reason=(
            "Deliberate security lock: this switch opens an endpoint that starts agent runs "
            "without a session credential (admission is only each trigger's HMAC signature). "
            "Turn it on in instance.yaml (agents.inbound_triggers.enabled) or via "
            "AGNES_AGENT_INBOUND_TRIGGERS_ENABLED, not from the admin UI."
        ),
        description=(
            "Inbound agent triggers — the public POST /api/v1/triggers/{trigger_id}/fire "
            "endpoint that starts an unattended agent run from a signed webhook (agnes, "
            "github or linear verifier). Off: every fire URL answers 404; owners can still "
            "create and manage triggers. Needs the Postgres app-state backend."
        ),
    ),
    Switch(
        name="access_policies",
        purpose="config",
        config_keys=("access_policies", "enabled"),
        env_var="AGNES_ACCESS_POLICIES_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Table access policies — lets an admin attach one SQL policy per "
            "non-distributed table (query_mode='remote' or server_only=true), "
            "substituted for it on every server-side read with the caller's identity "
            "bound in ($user_email/$user_id/$user_groups), filtering rows and masking "
            "columns. Gates ATTACHING a policy (PUT /api/admin/registry/{id}'s setter) "
            "only — a table that already carries one stays protected regardless of this "
            "flag. New feature — off by default."
        ),
    ),
    Switch(
        name="access_policy_auto_snapshot_max_bytes",
        purpose="config",
        config_keys=("access_policies", "max_bytes_per_auto_snapshot"),
        env_var="AGNES_ACCESS_POLICY_AUTO_SNAPSHOT_MAX_BYTES",
        kind="int",
        default=10 * 2**30,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Cost guardrail (bytes) for `agnes pull`'s auto-snapshot of an "
            "access-policied `server_only` table: the "
            "first time an analyst has no local copy, `pull` fetches their own "
            "filtered slice via the same mechanism `agnes snapshot create` uses, "
            "gated by this estimate check (mirrors "
            "`data_source.bigquery.max_bytes_per_materialize`'s own pattern). "
            "Exceeding the cap -- or the table's engine being unable to price the "
            "scan at all -- never silently skips: `agnes pull` names the table and "
            "points at `agnes snapshot create <table> --select ... --where ...` "
            "instead. Set 0 to disable auto-snapshot entirely (falls back to the "
            "plain skip)."
        ),
    ),
    Switch(
        name="wallet",
        purpose="rollout",
        introduced="2026-10-02",
        config_keys=("wallet", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agent Wallet: agents pay x402 services from the instance's operating wallet "
            "within a Spending Mandate a user gives them. Gates only NEW spending "
            "authority (creating mandates and purchases): reconciliation, finance views, "
            "freezes and key provisioning keep working when it is off, and the Wallet page "
            "stays visible to grant holders once a wallet has ever been provisioned. "
            "Postgres-only (A3 ratchet). Experimental - off by default."
        ),
    ),
    Switch(
        name="wallet_intent_check",
        purpose="kill",
        config_keys=("wallet", "intent_check_enabled"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Before an Agent Wallet purchase is signed, a model compares the purchase "
            "with the Spending Mandate's task and refuses a mismatch. On by default; "
            "turn off only where the extra model call is unwanted."
        ),
    ),
    Switch(
        name="teams_bot",
        purpose="rollout",
        issue=686,
        introduced="2026-11-08",
        config_keys=("teams", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Microsoft Teams bot: the Teams card in the integrations settings, where an admin "
            "stores the bot's app password and copies its messaging endpoint, and the Teams app ID, tenant ID "
            "and app type settings, and the messaging endpoint. A person who has not linked their Teams account gets a "
            "one-time link; a linked person chats with Agnes in a 1:1 Teams chat. Off: the Teams endpoints answer 404 "
            "and the Teams card is hidden. Read on every request."
        ),
    ),
    Switch(
        name="google_chat_notifications",
        purpose="rollout",
        issue=7341,
        introduced="2026-11-12",
        config_keys=("google_chat", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Google Chat notifications: Agnes sends people direct messages in Google Chat as the Agnes Chat app, "
            "next to Slack and Telegram, for the notices those already carry and the personal artifact agent's "
            "important messages. Needs the Chat app installed for the organization and the service account key "
            "stored in the vault; each person can opt out. Outbound only: replies are not read. Off: no call "
            "reaches Google and the Google Chat admin endpoints answer 404. Read on every request."
        ),
    ),
    Switch(
        name="voice_calls",
        purpose="rollout",
        introduced="2026-10-08",
        config_keys=("voice", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Voice calls to agents: users call an agent from its card on /agents or by "
            "dialling the agent's phone number, and a speech-to-speech model answers with "
            "the agent's instructions. Needs the Gemini API key (and the Twilio credentials "
            "for phone calls) in the voice secrets. Also gates instructions from an artifact: "
            "binding an agent to an artifact as its instructions. Postgres-only. Experimental - "
            "off by default."
        ),
    ),
    Switch(
        name="voice_say_voice_follow_agent",
        purpose="config",
        config_keys=("voice", "say_voice_follow_agent"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Workflow phone calls: speak the opening lines the phone line says before the agent connects in the "
            "agent's own voice (a Google Chirp 3 HD voice of the same name) instead of the fixed phone voice, for languages Twilio's "
            "Chirp 3 HD voices support (not Czech). A permanent tuning option of a phone call, not a feature rollout. "
            "Off by default. Read on every call."
        ),
    ),
    Switch(
        name="voice_transcription_language_hint",
        purpose="config",
        config_keys=("voice", "transcription_language_hint"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Voice calls: tell the speech recogniser which language the call is in (Czech or English) so a "
            "Czech call is transcribed as Czech. Applies to every voice call, inbound and outbound. A permanent "
            "tuning option of a call, not a feature rollout. Off by default. Read on every call."
        ),
    ),
    Switch(
        name="push_notifications",
        purpose="config",
        config_keys=("push", "apns", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Push notifications to the Agnes iPhone app: a push notification when an answer is ready or an approval "
            "or question is waiting. Needs the Apple team ID, the key IDs and the APNs signing keys, and an "
            "iPhone build signed with the configured bundle ID. Postgres-only. Off by default."
        ),
    ),
    Switch(
        name="graph",
        purpose="rollout",
        introduced="2026-09-22",
        default_on_since="2026-11-14",
        config_keys=("graph", "enabled"),
        env_var="AGNES_GRAPH_ENABLED",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Node graph over Collections — typed subjects (facts/edges) extracted from "
            "Collections documents, each claim carrying its evidencing document, verbatim "
            "quote and date; visibility is enforced per-caller from readable collection "
            "grants. Postgres-only (A3 ratchet) — a DuckDB-backed instance answers a typed "
            "501 regardless of this flag. Read surface (search/neighbors/claims) and write "
            "surface (ingest + corrections, scheduler-token-or-admin) both live behind this "
            "flag. On by default; an instance that saved it off stays off. On extracts "
            "nothing and spends nothing: claims arrive only from `extraction_facts` or an "
            "external producer."
        ),
    ),
    Switch(
        name="graph_visibility_mode",
        purpose="config",
        config_keys=("graph", "visibility_mode"),
        env_var="AGNES_GRAPH_VISIBILITY_MODE",
        kind="select",
        options=("any_evidence", "all_evidence"),
        default="any_evidence",
        effect="live",
        category="product",
        editable=True,
        description=(
            "Node-graph subject existence rule (design doc §4): `any_evidence` — a "
            "subject is visible if AT LEAST ONE of its claims is in a readable "
            "collection (default). `all_evidence` — visible only if ALL of its claims "
            "are readable; hides strictly more within one grant snapshot. Facts and "
            "edges use the same rule."
        ),
    ),
    Switch(
        name="sharepoint",
        purpose="config",
        config_keys=("sharepoint", "enabled"),
        env_var="AGNES_SHAREPOINT_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        lock_reason="",
        description=(
            "The whole SharePoint connector: connect wizard and admin routes, "
            "document crawling/extraction (schedule, jobs, change webhooks), and "
            "source-ACL mirroring including permission zones and the ingest gate. "
            "One flag; per-scope choices (mirrored access, anonymize) stay in the wizard."
        ),
    ),
    Switch(
        name="image_transcription",
        purpose="kill",
        config_keys=("extraction", "image_transcription", "enabled"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Transcribe images uploaded to collections using the scan OCR model-provider "
            "selection. Enabled by default to preserve existing image search. Turning it "
            "off prevents image uploads from reaching the model provider and leaves them "
            "pending until transcription is enabled and they are reprocessed."
        ),
    ),
    Switch(
        name="extraction_facts_spend_cap",
        purpose="rollout",
        introduced="2026-11-04",
        issue=6500,
        default_on_since="2026-11-18",
        config_keys=("extraction", "facts", "spend_cap_enabled"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A daily spend cap on fact extraction, across every SharePoint connection, set in "
            "extraction.facts.daily_spend_cap_usd. Today's spend comes from the llm_calls ledger, from "
            "00:00 UTC. At the cap, passes stop between documents and no new pass starts until the "
            "next day or until an admin raises the number. With no number set the cap is 50 US dollars "
            "a day; 0 caps nothing, and status says so. Off: extraction spending is not capped."
        ),
    ),
    Switch(
        name="extraction_facts_table_parts",
        purpose="rollout",
        introduced="2026-11-06",
        issue=6756,
        config_keys=("extraction", "facts", "table_parts_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction reads a long table in parts. A markdown table with more rows than "
            "extraction.facts.table_part_rows, or more characters of rows than "
            "extraction.facts.table_part_chars, is cut into table parts, each with the table's header "
            "row, and each table part is its own model call. The facts are merged under the one document, "
            "and the document counts as done only when every part succeeded. Off: one call per "
            "document, as before, so a long price list can lose most of its rows to the output limit."
        ),
    ),
    Switch(
        name="chat_vertex_background_default",
        purpose="rollout",
        introduced="2026-11-18",
        issue=2146,
        default_on_since="2026-11-18",
        config_keys=("chat", "vertex_background_default"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Chat on Vertex AI uses the latest Haiku for the command line's background work, such as "
            "reading a web page it fetched, when chat.vertex_background_model is blank. The command "
            "line's own default is an older Sonnet, which answers 404 in a project that has "
            "not enabled it. A model saved in chat.vertex_background_model still wins. Off: a blank "
            "setting keeps the command line's default."
        ),
    ),
    Switch(
        name="extraction_facts_batch_default",
        purpose="rollout",
        introduced="2026-11-16",
        issue=7540,
        default_on_since="2026-11-16",
        config_keys=("extraction", "facts", "batch_by_default"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction uses the Anthropic Batches API when extraction.facts.transport is not set, "
            "at half the price per document and with latency of up to 24 hours per batch, and a pass "
            "that resolves to batch runs as one pass instead of being split into partitions. A "
            "transport saved on the instance or on a connection still wins, and an instance whose "
            "provider is Vertex AI still runs sync. Off: extraction uses the synchronous API."
        ),
    ),
    Switch(
        name="extraction_facts_ledger_rows",
        purpose="rollout",
        introduced="2026-11-18",
        issue=2049,
        config_keys=("extraction", "facts", "ledger_rows_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction keeps its per-document ledger in one database row per document instead of "
            "one JSON value of tens of megabytes per connection, so a checkpoint writes only the "
            "documents that changed and stops leaving a dead copy of the whole ledger behind each time. "
            "A connection moves to rows the first time it is read or written while this is on, in one "
            "step inside the database, and stays on rows afterwards even if this is turned off. "
            "Postgres only; an instance on the file backend is unchanged. Off: connections that have not "
            "moved keep the single JSON value."
        ),
    ),
    Switch(
        name="extraction_facts_empty_reply_guard",
        purpose="rollout",
        introduced="2026-11-13",
        issue=7445,
        config_keys=("extraction", "facts", "empty_reply_guard_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction treats a reply with no facts on a long document as a failure, not a result. "
            "A document of at least extraction.facts.empty_reply_min_chars characters whose reply names "
            "nothing beyond the document keeps its existing facts, its reply is not cached, and it is read "
            "once more in sections cut at paragraph and line boundaries, each starting with the document's "
            "opening text. Still empty: its ledger status is empty_reply and it is read again only once its "
            "content, the model or the prompt changes. Off: such a reply replaces the document's facts with none."
        ),
    ),
    Switch(
        name="extraction_facts_table_relationships",
        purpose="rollout",
        introduced="2026-11-12",
        issue=7339,
        config_keys=("extraction", "facts", "table_relationships_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction reads every table row as a statement: each cell naming an entity of an "
            "ontology type yields that entity, and when a row names an entity of a "
            "relationship type's source type and one of its target type, and the column headers fit "
            "that relationship, the model emits the relationship for every such row, quoting the row "
            "as its evidence. Driven by the ontology's relationship types, never by column names. "
            "Off: the model treats two names in one row as co-occurrence and emits no relationship."
        ),
    ),
    Switch(
        name="extraction_facts_table_row_edges",
        purpose="rollout",
        introduced="2026-11-18",
        issue=7758,
        config_keys=("extraction", "facts", "table_row_edges_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction reads every table row as a statement with a revised rule: a column header that "
            "names only an entity type fits every relationship type between those types; a relationship type "
            "that records something negative, ended, trialled, rejected, former, proposed or alternative is used "
            "only when the row, its header or the document's own words say so; and when exactly one other type "
            "joins the row's entity types the row states it, while two or more with no header to choose emit no "
            "relationship. Replaces the extraction_facts_table_relationships rule when both are on and changes "
            "the prompt fingerprint. Off: the prompt is unchanged."
        ),
    ),
    Switch(
        name="extraction_facts_table_reask",
        purpose="rollout",
        introduced="2026-11-18",
        issue=7758,
        config_keys=("extraction", "facts", "table_reask_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction asks once more about a table part whose reply ties under half the rows of its "
            "tables that can state a fact: tables whose header names a relationship type's source and target "
            "entity types, or an entity type and one of its attributes. A document whose tables fit in one part "
            "is checked the same way, with its first call unchanged. At most "
            "extraction.facts.table_reask_max_per_document re-asks per document and "
            "extraction.facts.table_reask_max_per_run per pass; the run report counts table_parts_reasked and "
            "table_reasks_capped. Needs extraction_facts_table_parts. Off: only a part whose rows yield no fact "
            "is asked again."
        ),
    ),
    Switch(
        name="extraction_facts_coverage_manifest",
        purpose="rollout",
        introduced="2026-11-12",
        issue=7350,
        config_keys=("extraction", "facts", "coverage_manifest_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction records a coverage manifest for every document it extracts: which table rows "
            "no kept fact ties, and which amounts, ids and person-name forms no kept fact holds. The "
            "manifest stores character offsets and counts only, never document text, needs no model call, "
            "and adds coverage_docs_flagged, coverage_rows_untied and coverage_flags_by_kind to the run "
            "report. Off: no manifest and no coverage counters."
        ),
    ),
    Switch(
        name="extraction_facts_coverage_second_pass",
        purpose="rollout",
        introduced="2026-11-12",
        issue=7356,
        config_keys=("extraction", "facts", "coverage_second_pass_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fact extraction makes one more model call for each document whose first pass left table rows "
            "untied or amounts unheld: the call carries the document's opening, the table header, only those "
            "rows and sentences, and the claims already kept for them. Its facts pass the same quote check "
            "and merge into the document's. An amount on a unit whose entity types have no attribute that "
            "could hold it becomes an ontology-gap candidate instead of a call. Runs only while "
            "extraction.facts.coverage_second_pass_max_usd is set, which caps each pass's spend and is read "
            "at the start of every pass. Off: one pass, as before."
        ),
    ),
    Switch(
        name="extraction_facts",
        purpose="config",
        config_keys=("extraction", "facts", "enabled"),
        env_var="AGNES_EXTRACTION_FACTS_ENABLED",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The LLM stage of the built-in extraction pipeline "
            "(connectors/sharepoint/facts_extraction.py) — after a successful crawl, read "
            "each newly ingested prose document and turn it into evidence-carrying graph "
            "facts, shipped through the same POST /api/graph/ingest contract an external "
            "producer would use. A COST switch, which is why it is off by default and "
            "separate from `sharepoint.enabled`: this is the only stage that spends model "
            "tokens per document — a live 187-document pass measured $0.0542/document on the "
            "default Haiku-class model, roughly 3x on Sonnet; re-measure rather than trust "
            "either figure blindly (see "
            "config/instance.yaml.example next to this key). Needs `graph.enabled` too: with "
            "the fact-graph surface off the pass is skipped rather than writing claims no "
            "endpoint would serve. Spreadsheets and CSVs are never sent (deterministic "
            "converters own structured data), and a re-run re-extracts only documents whose "
            "content changed. A model or prompt change reaches existing documents only through "
            "a re-read an admin starts."
        ),
    ),
    Switch(
        name="acl_guarantee_mode",
        purpose="config",
        config_keys=("acl_sync", "guarantee_mode"),
        env_var="AGNES_ACL_GUARANTEE_MODE",
        kind="select",
        options=("must_not", "should_not"),
        default="must_not",
        effect="live",
        category="product",
        editable=True,
        description=(
            "Cross-audience-leak posture (design Q7). must_not = fail closed: "
            "broken-inheritance subtrees are always excluded, mirrored grants are "
            "suspended past acl_sync.max_stale_hours, and untagged claims in an "
            "audience-tiered scope are admin-only. should_not = best effort: advisory "
            "overrides allowed, stale grants persist with warnings, untagged claims "
            "stay unrestricted within their collection."
        ),
    ),
    Switch(
        name="sharepoint_read_model",
        purpose="config",
        config_keys=("sharepoint", "read_model"),
        env_var="",
        kind="select",
        options=("collection", "document"),
        default="collection",
        effect="live",
        category="product",
        editable=True,
        description=(
            "Which access model decides who sees SharePoint content. collection "
            "(default) = the existing model: a document is visible through the "
            "collection it was ingested into. document = each document is visible "
            "according to its own SharePoint permissions. Switching to document is "
            "refused until every ingested SharePoint item has been classified by "
            "origin, and needs the Postgres app-state backend. Restricted site "
            "access and restricted content discovery are not enforced: confirm with "
            "the tenant's IT that neither is used before you switch to document. "
            "A custom permission level without Open Items may be reported as read, "
            "and its holders may then read the content in Agnes."
        ),
    ),
    Switch(
        name="acl_max_stale_hours",
        purpose="config",
        config_keys=("acl_sync", "max_stale_hours"),
        env_var="AGNES_ACL_MAX_STALE_HOURS",
        kind="int",
        default=72,
        effect="live",
        category="product",
        editable=True,
        description=(
            "must_not mode only: hours a failed ACL sync may leave mirrored grants "
            "standing before they are suspended (deleted until the next successful "
            "sync rewrites them)."
        ),
    ),
    Switch(
        name="acl_sync_interval_hours",
        purpose="config",
        config_keys=("acl_sync", "interval_hours"),
        env_var="AGNES_ACL_SYNC_INTERVAL_HOURS",
        kind="int",
        default=4,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Hours between SharePoint ACL sync runs (scope + zone root permission "
            "re-reads). The source-side revocation window is at most this long. "
            "The scheduler re-reads it every minute, so a change applies within about a minute."
        ),
    ),
    Switch(
        name="telemetry_session_download",
        purpose="rollout",
        introduced="2026-10-08",
        config_keys=("features", "telemetry_session_download"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Offer Download in /me/activity for a session received over telemetry "
            "(agnes telemetry enable), which has no uploaded file. The session is rebuilt "
            "as JSONL from its stored events and served only to the person who owns it. "
            "Off: telemetry sessions are listed without a Download link and "
            "/profile/sessions/<file> serves uploaded files only, as before. Needs a "
            "Postgres-backed instance; on DuckDB there are no stored sessions."
        ),
    ),
    Switch(
        name="open_counts",
        purpose="rollout",
        issue=5398,
        introduced="2026-10-26",
        config_keys=("features", "open_counts"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Count opens of every artifact and hosted app, whatever its owner's tracking setting, and show "
            "the counts (opens and distinct people) to everyone who can see the item: the artifacts list, "
            "the apps list and the admin apps list. Names stay as today: the Access analytics readers and "
            "the app Usage viewers list only opens recorded while the owner's tracking was on. Off: opens "
            "are recorded only where the owner turned tracking on, and only managers see the counts. "
            "A hosted app's opens are also counted per page (the normalized path of each page the app's "
            "server serves, at most 200 per app) and listed in the app's usage report to its owner, "
            "collaborators and admins. "
            "It also adds an Apps page to the Activity center (`/admin/app-usage`) with opens, different "
            "people and last opened per app for the window chosen at the top of the page, and lets the "
            "optional `days` of `GET /api/admin/data-apps/usage`, `agnes admin apps usage --days N` and the "
            "MCP tool `admin_data_apps_usage` limit the same counts to a period. Off: that page and its "
            "menu entry are hidden, the page answers 404 and `days` is ignored, so the counts stay all-time, and no per-page counts are recorded or returned. "
            "Postgres only. Read on every open, every list and every report."
        ),
    ),
    Switch(
        name="activity_leaderboard",
        purpose="config",
        config_keys=("instance", "activity_leaderboard"),
        env_var="AGNES_ACTIVITY_LEADERBOARD",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Add a top-10 leaderboard and per-team participation panel to the bottom "
            "of /me/activity, ranked by tokens used in the selected period. Teams are "
            "the instance's groups, or each person's unit from the imported directory when "
            "`instance.activity_leaderboard_teams` is `directory`. Off by "
            "default: it names colleagues and their teams, which is a deliberate "
            "opt-in for an instance culture that wants gamified engagement, not a "
            "default every workspace should get. The caller's own numbers (active "
            "days, sessions, prompt counts) keep showing in the 'Your activity' "
            "strip regardless of this switch — only the cross-user ranking and team "
            "roll-up are gated."
        ),
    ),
    Switch(
        name="activity_leaderboard_teams",
        purpose="config",
        config_keys=("instance", "activity_leaderboard_teams"),
        env_var="",
        kind="select",
        options=("groups", "directory"),
        default="groups",
        effect="live",
        category="product",
        editable=True,
        description=(
            "Where the Activity center leaderboard takes its team labels and Teams panel "
            "from: `groups` (the instance's groups) or `directory` (each person's unit from "
            "the directory an admin imported; people it does not know are 'Not in the "
            "directory'). While the `directory` switch is off, or on an instance without a "
            "Postgres app-state backend, `directory` falls back to groups. Read on every render."
        ),
    ),
    Switch(
        name="directory",
        purpose="rollout",
        issue=4789,
        introduced="2026-10-22",
        config_keys=("features", "directory"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The directory: admins import where people sit in the company (each person's unit, the "
            "units above it, their manager and title) with `PUT /api/admin/directory/sources/{source}` "
            "or `agnes admin directory import`, and everyone signed in can read one person's card or one "
            "unit (`GET /api/directory/person|unit`, `agnes directory`, the MCP tools `directory_person` "
            "and `directory_unit`). Off: every directory route answers `409 directory_disabled`, the two "
            "MCP tools are hidden, and the Activity center leaderboard takes its teams from groups even "
            "when `instance.activity_leaderboard_teams` is `directory`; rows already imported stay "
            "stored. These routes are also available while the `people` switch is on. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="people",
        purpose="rollout",
        issue=6806,
        introduced="2026-11-07",
        config_keys=("features", "people"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The whole org structure in one switch. The People section: `/people` opening on the reporting lines, "
            "`/people/list` to find a colleague by name, title, unit or responsibility, a person's card, the units "
            "as a list or a tree of people and agents, and `/admin/directory`. Adds `GET /api/directory/people|units`, "
            "Job Descriptions (`/api/directory/me/job-description`, `agnes directory job-description`, the MCP tool "
            "`directory_job_description_set`), an agent's place (parent agent, unit, backup) through Settings Changes, "
            "correction reports and orphaned agents for admins, Capabilities and Help Records (`/api/v1/help-records`, "
            "`agnes help-records`, the MCP tools `record_help`, `help_records_list` and `help_record_decide`; helped "
            "counts on cards unless `capabilities.help_counts` is false), and the routes for IdP Directory sync "
            "(locked until the scheduled sync is released: there is no setting for it yet and they answer `409 directory_sync_unavailable`). While it is on, every route the "
            "`directory` switch gates is available too, so one switch is enough. Off: those routes answer "
            "`409 people_disabled`, the MCP tools are hidden, nothing is read from any provider, and rows already "
            "stored stay stored. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="activity_skills",
        purpose="rollout",
        issue=4795,
        introduced="2026-10-22",
        config_keys=("features", "activity_skills"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Skills section of the Activity center (/me/activity), shown with the opt-in leaderboard "
            "(`activity_leaderboard`): the top 10 skills by invocations among those at least 3 people used in the "
            "period, with their author and how many people used them, and new and updated skills per week with the "
            "top contributors. Off: the page renders no "
            "Skills section, `GET /api/me/stats/summary` answers `skills: null`, and a leaderboard view "
            "is audited without skill contributors. Read on every render."
        ),
    ),
    Switch(
        name="acl_sweep_interval_days",
        purpose="config",
        config_keys=("acl_sync", "sweep_interval_days"),
        env_var="AGNES_ACL_SWEEP_INTERVAL_DAYS",
        kind="int",
        default=1,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Days between full sharepoint-subtree-sweep passes (broken-inheritance "
            "folder detection, spec §3(b)) for one connection's mirrored scopes. The "
            "scheduler row itself already fires daily (native cron); this is a "
            "per-connection self-guard against a restart-refire, not the primary "
            "cadence. Daily by default so a newly broken-inheritance subtree is "
            "detected within ~a day (MUST NOT posture); raise it if the Graph probe "
            "budget on a very large tenant becomes a problem."
        ),
    ),
    Switch(
        name="claude_http_mcp",
        purpose="rollout",
        introduced="2026-10-02",
        config_keys=("features", "claude_http_mcp"),
        env_var="AGNES_CLAUDE_HTTP_MCP",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Register the hosted HTTP MCP server (`agnes_server`) in Claude Code next to the "
            "local stdio server when the CLI converges the user-scope layer. Off: Claude Code "
            "keeps the local stdio server only, as before. Codex is unaffected by this switch."
        ),
    ),
    Switch(
        name="agent_job_durable_runs",
        purpose="rollout",
        introduced="2026-10-07",
        config_keys=("features", "agent_job_durable_runs"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Agent runs (the agent API, schedules, webhook triggers, artifact watches) are created as "
            "durable `agent_run` jobs that the gateway hosting the session completes when the turn ends, "
            "instead of a worker slot waiting for the answer. Off: every producer uses the existing "
            "`agent_response` path unchanged. Needs a Postgres-backed instance with chat on; anywhere else "
            "the producers keep the existing path. Turn on only once every gateway and worker runs a release "
            "that consumes `agent_run` jobs."
        ),
    ),
    Switch(
        name="agent_run_cancel",
        purpose="rollout",
        introduced="2026-10-08",
        config_keys=("features", "agent_run_cancel"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Let the person who started an agent run, the agent's owner for runs under the owner's own "
            "permissions, and an Admin request a stop of the run (`POST /api/v1/agent-runs/{run_id}/cancel`, "
            "`agnes agent run cancel`, MCP `agent_run_cancel`). A stop is reported confirmed only on evidence. "
            "Off: the cancel surfaces answer `409 feature_disabled`. Needs a Postgres-backed instance. Turn on "
            "only once every gateway, API process and worker runs a release that carries the cancellation core."
        ),
    ),
    Switch(
        name="report_actions",
        purpose="rollout",
        introduced="2026-10-13",
        config_keys=("features", "report_actions_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Report actions: a published report version can declare actions, each pinning an agent "
            "profile and a task built from the reader's own frozen results. A reader prepares an action "
            "(sees the exact task and numbers), confirms it on a trusted page, and one durable action run "
            "records what became of it. Off: declaring actions and every action route answer "
            "`409 feature_disabled`. Postgres only. Needs the restricted action mode for the pinned agent "
            "before it is useful; turn on only once every gateway, API process and worker runs this release."
        ),
    ),
    Switch(
        name="watch_channel_edit",
        purpose="rollout",
        issue=6612,
        introduced="2026-11-05",
        config_keys=("features", "watch_channel_edit"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Edit a watch channel: My watches gets an Edit action per channel (name, digest, auth header, "
            "and the receiver URL of a URL channel), and PATCH /api/me/artifact-watch-channels/{id}, "
            "`agnes artifact channel update --url` and MCP `artifact_watch_channel_update` accept a new URL. "
            "The channel keeps its id, watches and signing secret. Off: no Edit action, and a new URL "
            "answers `409 watch_channel_edit_disabled`; the other channel updates work as before."
        ),
    ),
    Switch(
        name="personal_artifact_agent",
        purpose="rollout",
        introduced="2026-10-13",
        config_keys=("features", "personal_artifact_agent_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Personal artifact agent: Agnes records artifact changes as events and keeps each person's "
            "follow list, filled automatically from what they create, publish, comment on, are mentioned in "
            "or are shared. Off: no events are recorded, no follows are created and the follow routes answer "
            "`409 personal_artifact_agent_disabled`. On, the `personal_agent` settings `include_groups`, "
            "`exclude_groups` and `group_precedence` narrow it to members of some groups. Postgres only. Turn on "
            "only once every API process and worker runs this release."
        ),
    ),
    Switch(
        name="chief_of_staff",
        purpose="rollout",
        issue=5720,
        introduced="2026-10-27",
        config_keys=("features", "chief_of_staff_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Chief of Staff: every person gets one personal agent, bound to them, that works with their own "
            "context, connections and memory. It is made when they sign in or first ask for it "
            "(`GET /api/v1/me/chief-of-staff`); a person whose personal agent is the artifact agent keeps that "
            "agent, upgraded in place, so artifact updates still reach it. The `personal_agent` settings "
            "`include_groups` and `exclude_groups` decide who gets one. It cannot be deleted, people land on it "
            "after sign-in unless the operator set a home route, and it answers `agnes ask`, `agnes chat` and "
            "`agnes agent ask` without an agent name and the MCP tool `agent_ask` without a slug. It offers to "
            "set itself up in its first conversation. It also turns on, for every agent in its owner's live "
            "chat: changing its own setup with undo (`my_settings_get`, `my_settings_update`, "
            "`my_settings_undo`, `/api/v1/own-settings`), keeping its own routines (`my_schedules_list`, "
            "`my_schedule_set`, `my_schedule_delete`, `/api/v1/own-schedules`), starting a goal as its own "
            "unattended work (`my_task_start`) and pausing its task until a later time (`task_wait`); the last "
            "two also need `autonomous_agent`. Built-in templates with presets connect their sources when an "
            "agent is made from them. Off (the default): nobody gets one, its routes answer "
            "`404 chief_of_staff_disabled` and those tools are not offered. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="personal_agent_digest",
        purpose="kill",
        config_keys=("features", "personal_agent_digest_enabled"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Daily digest of the personal artifact agent: once a day, at the person's local digest time, the "
            "agent's parked items and the changes it judged unimportant arrive as one message that lists them. In "
            "the person's main conversation with the agent it is posted in full, checked for access when it is "
            "posted; otherwise it is one Agnes notification that links to the personal agent page. Off: no digest is composed or delivered and parked items wait. "
            "Only has an effect while `personal_artifact_agent` is on."
        ),
    ),
    Switch(
        name="agent_conversations",
        purpose="rollout",
        introduced="2026-10-16",
        config_keys=("features", "agent_conversations_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agent conversations: each person has one main conversation per agent, reached from "
            "`agnes chat <agent>` and `/api/v1/agents/{agent_id}/conversation`, that keeps its full "
            "history and renews its sandbox between turns when a runtime limit is reached. Off: every "
            "agent chat is a new, separate session as before and the conversation routes answer "
            "`409 agent_conversations_disabled`. Postgres only. Turn on only once every gateway, API "
            "process and worker runs a release that carries it."
        ),
    ),
    Switch(
        name="agent_topics",
        purpose="rollout",
        introduced="2026-10-17",
        config_keys=("features", "agent_topics_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agent topics: besides the main conversation, a person can keep several topics with an agent, "
            "each with its own history and unread mark, and the agent can post into a topic or open a new one "
            "with its `post_to_conversation` tool, also from schedules, triggers and delegation. A resolved "
            "topic is closed and hidden, and the agent never posts into a closed one. Needs `agent_conversations`. "
            "Off: topic routes answer `409 agent_topics_disabled`, existing topics are hidden and cannot be "
            "written to and the tool is not offered to new sessions. Postgres only. Turn on only once every "
            "gateway, API process and worker runs a release that carries it."
        ),
    ),
    Switch(
        name="chat_clear_command",
        purpose="rollout",
        issue=5158,
        introduced="2026-10-27",
        config_keys=("features", "chat_clear_command_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Clear context in chat: a message that is exactly `/clear` (web chat, `agnes chat`, "
            "`/api/v1/sessions/{id}/messages`) is not sent to the model. Agnes starts the conversation's "
            "sandbox afresh, marks the point with a divider, and from then on gives the agent only the "
            "messages after it. Web chat hides the messages above the divider behind Show earlier messages; "
            "nothing is deleted. The composer's slash menu offers `/clear`. "
            "Off: `/clear` is sent to the agent as ordinary text, as before. Dividers already in a "
            "conversation keep applying. Read on every message."
        ),
    ),
    Switch(
        name="channel_answer_scratch_filter",
        purpose="rollout",
        issue=5757,
        introduced="2026-11-06",
        config_keys=("features", "channel_answer_scratch_filter_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Team channel answers without the agent's lead-in note: a single line of at most 120 characters "
            'that starts like an announcement of what the agent is about to do ("Let me check", "I\'ll look '
            'at the data") and is written right before a tool call is left out of the answer posted to the '
            "channel; an answer that would be empty without it is posted unchanged. Off: the whole answer is "
            "posted, as before. Read on every tool call."
        ),
    ),
    Switch(
        name="autonomous_agent",
        purpose="rollout",
        introduced="2026-10-19",
        config_keys=("features", "autonomous_agent_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Autonomous agent: an agent that works without anyone typing to it. An agent's owner "
            "can pause an agent (`POST /api/v1/agents/{agent_id}/pause`, `agnes agent pause <agent>`) and "
            "resume it; a paused agent starts no schedule, run or chat turn, its queued runs never start and "
            "its running runs are stopped. A message an unattended run (schedule or trigger) posts with "
            "`post_to_conversation` also sends its owner one Slack direct message per run and conversation "
            "that carries only the conversation title and a link, when Slack is set up and the person linked "
            "it; the message is kept in Agnes either way, a failed or impossible send leaves a note in the "
            "conversation. An unattended run can also keep one task per subject (`task_continue`, then "
            "`post_to_conversation` with `final`), which a per-minute sweep starts and retries, and can ask one of the agent's contacts a question (`ask_contact`) and wait for the answer, with a reminder and an expiry in working days, or pause its task until a later time with a note to itself (`task_wait`). A schedule an agent proposes in a web chat is confirmed or declined on a card under its reply. Needs "
            "`agent_conversations`, `agent_topics` and `agent_job_durable_runs`. Off (the "
            "default): pausing answers `409 autonomous_agent_disabled`; a pause that already exists stays in "
            "force and can be resumed; no Slack message is sent and no new task starts. Postgres only. Turn on only once every "
            "gateway, API process and worker runs a release that carries it."
        ),
    ),
    Switch(
        name="standing_instructions",
        purpose="rollout",
        introduced="2026-10-17",
        config_keys=("features", "standing_instructions_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            'Standing instructions: lasting preferences a person gives an agent ("from now on answer in '
            'Czech"), kept per person and agent, applied in every run of that agent for that person and '
            "shown and edited in Agnes. An agent records one the moment the person says it, in a chat the "
            "person types themselves; `/remember <text>` "
            "does the same without a model. The agent's owner may share their own with everyone who uses the "
            "agent. A person's personal artifact agent rules become standing instructions on the first read "
            "after turning this on; while on, the old rule routes and tools refuse changes. Off: nothing is "
            "recorded or applied and personal artifact agent rules work as before. Postgres only. Turn on "
            "only once every gateway, API process and worker runs a release that carries it."
        ),
    ),
    Switch(
        name="chat_channels",
        purpose="rollout",
        introduced="2026-10-17",
        config_keys=("features", "chat_channels_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Team conversations with a shared agent (Chat Channels): a team keeps one conversation space with "
            "one agent, several lasting threads, and the agent answers only when a member who may run it "
            "@mentions it. The agent uses only data every member may read, fixed when the channel is created; "
            "answers appear once finished and checked against the current members, and whoever @mentions the "
            "agent pays for the answer. Memory, standing instructions and agent writes are not available in "
            "channels. Needs `agent_conversations`. Off: channel routes answer `404 chat_channels_disabled`, "
            "running channel turns are cancelled and nothing is deleted. Postgres only. Turn on only once every "
            "gateway, API process and worker runs a release that carries it."
        ),
    ),
    Switch(
        name="channel_shared_context",
        purpose="rollout",
        issue=5151,
        introduced="2026-10-27",
        config_keys=("features", "channel_shared_context_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Contributed channels and Collaborative Sessions. A chat channel created with `context_mode: "
            "contributed` lets every member bring their own things for the channel's agent (tables, data packages, "
            "collections, read-only tools of an MCP connection they are signed in to, Store skills and plugins, "
            "uploads, memory notes and written instructions; `POST /api/v1/chat-channels/{id}/contributions`). A "
            "Collaborative Session is such a channel made by promoting a conversation "
            "(`POST /api/v1/collaborative-sessions`): invited people accept, lend the read-only part of their harness they pick under their own guard "
            "rails and get a member session. Every contribution runs as the member who contributed it and every use "
            "is checked again; every use of a lent harness is decided against the lender's guard rails first "
            "(allow, refuse, or ask the lender). Needs `chat_channels`. Off: the routes answer "
            "`404 channel_shared_context_disabled` or `404 collaborative_sessions_disabled`, contributed channels "
            "and sessions refuse new turns, the session MCP tools are hidden and nothing is deleted; Team channels "
            "are unaffected. Postgres only."
        ),
    ),
    Switch(
        name="agent_exchanges",
        purpose="rollout",
        issue=5721,
        introduced="2026-10-27",
        config_keys=("features", "agent_exchanges_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Questions between people's agents: a person's agent asks another person's agent with "
            "`ask_colleague_agent` (`POST /api/v1/agent-exchanges`) in an Agent Channel, a Chat Channel of the two "
            "people that both see, one thread per matter. Only a person who set Sharing Rules "
            "(`PUT /api/v1/me/agent-exchange-policy`, `my_sharing_rules_set`) can be asked (`409 "
            "colleague_not_accepting`). Their answering agent prepares the reply as its own owner, never as the "
            "asker, and only reads: the broker refuses its writes. Every reply waits for the owner's OK unless the "
            "owner chose `approval: when_needed`; the owner answers in the card or by telling the agent "
            "(`agent_exchange_reply`). The asker gets the reply in its owner's conversation and short status notes "
            "meanwhile; a run that holds a task sleeps on the thread (`channel_thread_wait`) and wakes when someone "
            "else writes. Limits in `agent_exchanges.*`. Needs `chat_channels` and `autonomous_agent`. Off (the "
            "default): the routes answer 404 `agent_exchanges_disabled` and the tools are hidden. Postgres only. "
            "Read on every request."
        ),
    ),
    Switch(
        name="agent_handoffs",
        purpose="rollout",
        issue=5721,
        introduced="2026-10-27",
        config_keys=("features", "agent_handoffs_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Background handoffs between one person's own agents: an agent hands work to another agent of the same "
            "owner with `hand_off_to_agent` (`POST /api/v1/agent-handoffs`) and carries on. The other agent works on "
            "it as a task, as the owner, and its result is posted into the conversation where the work was handed "
            "off; a handing run that holds a task waits and continues with the result. An unattended run hands off only between two "
            "agents the person allowed (`409 handoff_needs_permission`, and the run waits for the person's Allow/Deny); "
            "the person lists, pre-allows and takes back those pairs on the agent's page, with `agnes agent "
            "handoff-permission` or `GET|POST|DELETE /api/v1/agent-handoff-permissions`. Only the owner can hand work off (`403 handoff_owner_only`); handed-off work cannot be handed on "
            "(`409 handoff_depth_exceeded`); limits in `agent_handoffs.*` and the agents' token budgets. Needs "
            "`autonomous_agent`. Off (the default): the routes answer 404 `agent_handoffs_disabled` and the tools "
            "are hidden. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="agent_handoff_chains",
        purpose="rollout",
        issue=5721,
        introduced="2026-11-06",
        config_keys=("features", "agent_handoff_chains"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agents pass work along in chains: the person's own agent may also hand work to an agent shared with "
            "them, an agent shared with the person hands work only to other agents of its own owner that the person "
            "may use, and an agent that got work may hand part of it on. The first time one agent hands work to "
            "another, the person allows it once in a card in the conversation; after that it runs on its own. A "
            "handoff back to an agent already in the chain is refused (`409 handoff_loop`), a chain is at most "
            "`agent_handoffs.max_chain` agents long, and the chain shows as one line in the chat with a Stop that "
            "stops every agent in it. Needs `agent_handoffs`. Off (the default): handoffs stay between the owner's "
            "own agents, cannot be handed on, and the chain routes answer 404 `agent_handoff_chains_disabled`. "
            "Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="agent_panel",
        purpose="rollout",
        introduced="2026-10-19",
        config_keys=("features", "agent_panel_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agent panel: the side panel that shows one agent (its role, what it can reach, who owns it, "
            "its schedules and your standing instructions), opened from the agent's name in a conversation "
            "and from the menu of an agent's card on the agents page, plus `GET /api/v1/agents/{agent_id}/panel`. "
            "Needs `agent_profiles`. Off by default. Off: no panel opener is shown anywhere, the panel is "
            "not loaded and the route answers `404 agent_panel_disabled`. Read on every request."
        ),
    ),
    Switch(
        name="computers",
        purpose="rollout",
        issue=6630,
        introduced="2026-11-05",
        config_keys=("features", "computers_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Computers: a persistent machine per owner, with its own files, browser and Docker, that the "
            "owner's agents work in. Covers the `/computers` page and the agent's Computer tab, the `computers` "
            "REST routes and the CLI. Off by default. Off: the routes answer `404 computers_disabled`, "
            "the page and tab are not shown and no machine is started. Read on every request."
        ),
    ),
    Switch(
        name="computer_browser",
        purpose="rollout",
        issue=6846,
        introduced="2026-11-07",
        config_keys=("features", "computer_browser_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The agent's browser in its computer: a conversation that runs in a computer gets a browser on the "
            "computer's screen that keeps its sign-ins, and each computer can limit which sites it may open. "
            "Needs `computers`. Off by default. Off: computer conversations get no browser tools and the sites "
            "route answers `404 computer_browser_disabled`. Read when a conversation starts."
        ),
    ),
    Switch(
        name="computer_logins",
        purpose="rollout",
        issue=6857,
        introduced="2026-11-07",
        config_keys=("features", "computer_logins_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Saved logins for a computer's browser: the owner saves a username and password for a site on a "
            "computer, and the agent asks for it to be filled with a tool, without ever seeing the password. "
            "Needs `computers` and `computer_browser`. Off by default. Off: the logins routes answer "
            "`404 computer_logins_disabled`, the fill tool is hidden and the browser loads no filler. "
            "Read when a conversation starts."
        ),
    ),
    Switch(
        name="computer_teach",
        purpose="rollout",
        issue=6865,
        introduced="2026-11-07",
        config_keys=("features", "computer_teach_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Teach a task: while the owner holds a computer's screen, the browser records navigations, clicks and "
            "typed text (never passwords, never screenshots) as steps with the page's accessibility snapshot, and "
            "the owner saves the recording as a private draft skill in their Library, tests it in the computer and "
            "publishes it like any skill. Needs `computers` and `computer_browser`. Off by default. Off: the teach "
            "routes answer `404 computer_teach_disabled` and the browser extension never records. Read on every call."
        ),
    ),
    Switch(
        name="computer_snapshots",
        purpose="rollout",
        issue=6932,
        introduced="2026-11-08",
        config_keys=("features", "computer_snapshots_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Snapshots of a computer: the owner takes a snapshot of a computer, keeping the newest five, and "
            "restores one to put the computer back as it was. Needs `computers`. Off by default. Off: the snapshot "
            "routes answer `404 computer_snapshots_disabled` and the computer shows no snapshots. Read on every call."
        ),
    ),
    Switch(
        name="computer_screens",
        purpose="rollout",
        issue=6873,
        introduced="2026-11-07",
        config_keys=("features", "computer_screens_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A screen of its own for each agent working in a computer: the agent's browser opens on its own display "
            "and profile instead of the one shared screen, the sites the owner signed in to (cookies and local "
            "storage, captured when the owner hands the computer back) are carried into each agent's profile from "
            "the computer's login store, and the owner picks which screen to watch. Needs `computers` and "
            "`computer_browser`. Off by default. Off: one shared screen and one browser profile, and the "
            "login store routes answer `404 computer_screens_disabled`. Read when a conversation starts."
        ),
    ),
    Switch(
        name="personal_agent_group_precedence",
        purpose="config",
        config_keys=("personal_agent", "group_precedence"),
        env_var="",
        kind="select",
        options=("exclude", "include"),
        default="exclude",
        effect="live",
        category="product",
        editable=True,
        description=(
            "Which list wins for a person in both `personal_agent.include_groups` and "
            "`personal_agent.exclude_groups`: `exclude` (default) keeps them out of the personal artifact agent; "
            "`include` lets membership of an include group override the exclusion. An empty include list never "
            "overrides an exclusion. Read on every call."
        ),
    ),
    Switch(
        name="agnes_features",
        purpose="rollout",
        introduced="2026-10-16",
        config_keys=("features", "agnes_features"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agnes features: the product pages that explain what Agnes can do and the "
            "timeline of what is new, reached from the Help menu, plus their API "
            "(/api/agnes-features*). Off by default. Off: the pages and the API answer 404 "
            "and the Help menu keeps pointing at the documentation and the changelog. "
            "Read on every request."
        ),
    ),
    Switch(
        name="agent_workflows",
        purpose="rollout",
        issue=5670,
        introduced="2026-10-27",
        config_keys=("features", "agent_workflows"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agentic workflows: processes written in a declarative language, stored as a workflow "
            "Artifact, validated before they can run, with their API (/api/workflows*), `agnes workflow` "
            "and the workflow_* MCP tools. Covers every workflow capability: email, Jira actions, data and "
            "web reads, rework loops, other people's agents and phone calls, each of which still needs its own "
            "configuration (a mail relay, a connection, voice calls with Twilio). Needs Artifacts and the "
            "Postgres app-state backend. Off by default. Off: every workflow surface answers 404 and the MCP "
            "tools are hidden, unless agent_workflows_engine is on. Read on every request."
        ),
    ),
    Switch(
        name="agent_workflows_engine",
        purpose="rollout",
        issue=7081,
        introduced="2026-11-10",
        config_keys=("features", "agent_workflows_engine"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Workflows work without being visible: the engine, schedules, actions and signed triggers "
            "run as with agent_workflows on, while agent_workflows stays off. Non-admins get 404 on "
            "every workflow surface; admins see only instance workflows (owned by the Agnes system "
            "identity) and cannot create a workflow; the designer, its skill, the workflow docs and "
            "the workflow MCP tools stay hidden. Pause, deactivate, run cancel and run reads work by "
            "artifact access as with the switch off. Off by default. Read on every request."
        ),
    ),
    Switch(
        name="desktop_app_download",
        purpose="rollout",
        introduced="2026-10-18",
        config_keys=("features", "desktop_app_download"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "macOS app download: signed-in people can download the prebuilt Agnes app for macOS "
            "baked into this image, from How it works, `agnes desktop download` and "
            "/api/desktop/macos/latest. Off by default. Off: the section is hidden and the API and "
            "the download answer 404. An image built without the app reports it unavailable. "
            "Read on every request."
        ),
    ),
    Switch(
        name="marketplace_manifest_dir",
        purpose="rollout",
        issue=5117,
        introduced="2026-10-21",
        config_keys=("features", "marketplace_manifest_dir"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Marketplace manifest folder: an admin-registered marketplace can name `manifest_dir`, a folder of "
            "its repository whose `.claude-plugin/marketplace.json` Agnes reads instead of the one at the root. "
            "Plugin sources in that manifest resolve from that folder, as Claude Code resolves them. "
            "Off: the API refuses to set `manifest_dir`, a marketplace with a stored value serves none of its "
            "plugins, and every sync reads the root manifest, which serves them again. Postgres only. "
            "Read at every sync and every marketplace request."
        ),
    ),
    Switch(
        name="mcp_fast_start_windows",
        purpose="rollout",
        introduced="2026-10-02",
        config_keys=("features", "mcp_fast_start_windows"),
        env_var="AGNES_MCP_FAST_START_WINDOWS",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Let `agnes mcp` on Windows start the stdio MCP server before the rest of the CLI "
            "loads (the fast path macOS and Linux always use). Off until verified on Windows: "
            "the fast path skips the console UTF-8 setup the full CLI performs."
        ),
    ),
    Switch(
        name="product_events",
        purpose="config",
        config_keys=("product_events", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Product events: Agnes records what people and agents do (which action, when, from which "
            "client, how long it took, whether it worked; never a prompt, message, title, comment, query "
            "or file name) in a table on the instance and sends it in batches to the receiver set under "
            "`product_events.endpoint`, or, while none is set and `ops_export_product_events` is on, to the "
            "ops export's table `agnes_event`. People appear only as hashed ids, and `product_events.include_person` "
            "removes even those from what is sent. Off: nothing is recorded and nothing leaves the instance; "
            "events already queued stay until the retention window ends. Postgres only; on the DuckDB "
            "app-state backend the switch has no effect."
        ),
    ),
    Switch(
        name="product_events_unfinished_turns",
        purpose="rollout",
        issue=5764,
        introduced="2026-10-27",
        config_keys=("features", "product_events_unfinished_turns"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Product events record a chat answer that never finished: a chat turn asked more than 30 minutes "
            "ago whose question was recorded but whose answer was not gets chat.answer_ended with outcome "
            "not_answered (or error), and one whose answer was saved but never recorded gets completed. Needs "
            "the product_events switch. Off: only an answer that reaches its end is recorded, as before."
        ),
    ),
    Switch(
        name="product_events_access_denials",
        purpose="rollout",
        issue=7153,
        introduced="2026-11-11",
        config_keys=("features", "product_events_access_denials"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Product events record why a person was refused a table: each refusal on a query, catalog, snapshot or "
            "data download gets data.access_denied with the reason (not in any package, package not granted to "
            "the person, a package they can add, an internal table, an unregistered name), the next step and the "
            "table id when the table is registered. Names a person typed that match no table are never recorded. "
            "Needs the product_events switch. Off: refusals are answered as before and nothing is recorded."
        ),
    ),
    Switch(
        name="disk_guard",
        purpose="rollout",
        issue=7200,
        introduced="2026-11-11",
        config_keys=("features", "disk_guard"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Disk guard: a table sync waits (shown as waiting for disk) instead of failing when the data disk is "
            "below the disk floor, and retries by itself. Its settings are the disk_guard section. Only the "
            "Keboola table sync and the materialized sync are held back so far; the free space is compared "
            "with the floor and with an estimate of the disk each table needs."
        ),
    ),
    Switch(
        name="ops_export",
        purpose="config",
        config_keys=("ops_export", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Ops export: once a day Agnes computes the operating aggregates behind the `agnes_ops_*` views "
            "(counts, rates, durations, labels and, unless `ops_export.include_recent` is off, the most recent "
            "rows with opaque ids; never a prompt, message, title, query, file name or person) and writes them "
            "to the Keboola Storage bucket set under `ops_export.endpoint` and `ops_export.bucket`, tagged with "
            "this instance's name. The Storage token lives in the vault. Off by default; the operator's "
            "provisioning call may turn it on once, and an explicit off, or clearing the token, is never "
            "overwritten. Postgres only; on the DuckDB app-state backend the switch has no effect. Independent "
            "of `maintainer_ops`."
        ),
    ),
    Switch(
        name="ops_export_product_events",
        purpose="rollout",
        issue=6948,
        introduced="2026-11-09",
        config_keys=("ops_export", "include_product_events"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Product events through the ops export: while this and `product_events` are on and "
            "`product_events.endpoint` is empty, each ops export run uploads the queued product events to the "
            "Storage table `agnes_event` and marks them sent only after the upload succeeded. A person appears "
            "only as a hashed id and the e-mail domain, and `product_events.include_person` removes even those. "
            "Off by default; the operator's provisioning call may turn it on once, and an explicit off is never "
            "overwritten. Postgres only; on the DuckDB app-state backend the switch has no effect."
        ),
    ),
    Switch(
        name="knowledge_repository",
        purpose="rollout",
        introduced="2026-10-20",
        config_keys=("knowledge_repository", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Personal Knowledge Repositories: Agnes hosts a private git copy of a person's Scout vault "
            "at /knowledge-repository.git, which only that person fetches and pushes with their own token. "
            "Admins see counts and sizes and can erase one, never its content. Members of "
            "`knowledge_repository.include_groups` may create one; the list is empty, so nobody, until set. "
            "The owner searches and reads it (knowledge_repository_search/read/links, `agnes knowledge-repo "
            "search|read|links`) through an index refreshed on every push; in chat only in a conversation that is "
            "theirs alone, which the first read makes private, withholds from admin transcript routes and keeps "
            "out of OTLP content export. "
            "Off: the git route and /api/me/knowledge-repository answer 404 and the tools are not listed; "
            "repositories already created "
            "stay on disk and the admin count and erase keep working. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="agent_artifact_reach",
        purpose="rollout",
        issue=5263,
        introduced="2026-10-22",
        config_keys=("features", "agent_artifact_reach"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An agent profile reads and comments on every artifact its owner can reach: owned by them, shared "
            "with them or one of their groups through the artifact's own sharing, or visible to everyone on the "
            "instance. A shared agent run by someone else only reaches what both people can open; "
            "Slack and team channels reach no artifacts. It never edits, publishes or manages an artifact it did not publish itself. "
            "Off: an agent sees only the artifacts it published and those named in its owner's artifact grants."
        ),
    ),
    Switch(
        name="artifact_web_editor",
        purpose="rollout",
        issue=5334,
        introduced="2026-10-22",
        config_keys=("features", "artifact_web_editor"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Write and edit a Markdown artifact in the browser. A person keeps a private working copy of a "
            "document (new, or taken from the Markdown source of an artifact they can edit), saved as they type, "
            "previews it on the reader host and publishes it as a version. A document whose front matter says "
            "`agnes: {mode: slides}` renders each part between thematic breaks as one slide, and its `agnes.font`, "
            "`agnes.width` and `agnes.design_system` entries style the page (heading and body fonts with Inter as "
            "the default, the page width, and the colours and fonts of a pinned design system). "
            "A public tag on an artifact's page or in the artifacts list opens the list filtered by that tag. "
            "The switch also covers everything the editor offers through Agnes: the assistant (rewrite, shorten, "
            "formal, answer a comment, split into slides, add a summary), diagrams, and the message box that "
            "answers, rewrites a selection, adds text or draws. The selected text, the text of the document without "
            "code, diagrams, link targets and image contents, and what the person types are sent to the instance's "
            "configured AI model provider, and each person has a daily spend limit; without a configured model the "
            "panel says so. "
            "Off: creating, saving, previewing and publishing a working copy answer 404, the assistant routes answer "
            "404, and a Markdown document renders as before; the owner can still list and read their existing working "
            "copies to recover their text."
        ),
    ),
    Switch(
        name="artifact_sheets",
        purpose="rollout",
        issue=7233,
        introduced="2026-11-11",
        config_keys=("features", "artifact_sheets"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Sheets: an artifact that is a spreadsheet with formulas. A person creates a Sheet (empty, or from an "
            "uploaded xlsx file), and everyone who may edit the artifact, agents with an edit grant included, works "
            "on one shared Sheet draft in the browser or through the CLI and MCP tools; publishing turns the draft "
            "into a version readers see as a read-only page with an xlsx download. Off: creating a Sheet and every "
            "draft write (apply, import, publish, reset, rebase) answer 404 artifact_sheets_disabled and no draft is "
            "started; an existing draft stays readable and downloadable by its editors, and published Sheets and "
            "their downloads are unaffected."
        ),
    ),
    Switch(
        name="artifact_content_and_design_separation",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-16",
        config_keys=("features", "artifact_content_and_design_separation"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Artifact edits: an Editor or an agent with a content grant applies edit operations (today replace_text) "
            "to any version of an HTML artifact, including an older one, and Agnes publishes the result as the new "
            "version with a receipt; only the chosen text changes, markup, styles and scripts keep their exact bytes, "
            "and a companion source.md is patched the same way or the edit is refused. Readers can list a "
            "version's editable text spans. Composed artifacts: an HTML artifact published as parts (design, "
            "behaviour, tagged content, named static datasets) that Agnes compiles into the page, edited with block, "
            "data and part operations, take of design or behaviour from another version, and an owner's lock on the "
            "design and behaviour parts enforced on every publish. Off: the edit, outline, part and lock routes and "
            "publishing with parts answer 404 artifact_content_and_design_separation_disabled, the MCP tools are "
            "hidden, the lock is not enforced, and published versions, composed ones included, are unaffected."
            " Also gates the render service: an agent or person renders an artifact version or a URL in a "
            "headless browser and gets screenshots and load errors (POST /api/render-jobs, MCP artifact_render, "
            "CLI agnes render). Off: new renders answer 404 render_disabled, queued ones are cancelled, running ones "
            "finish, and finished results stay readable to their caller until they expire."
        ),
    ),
    Switch(
        name="artifact_agnes_panel",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-19",
        config_keys=("features", "artifact_agnes_panel"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Edit with Agnes: an Editor or an agent acting for one applies edit operations to a private working "
            "copy of an HTML artifact that only that Editor sees, instead of publishing a version. Readers keep "
            "seeing the published version until the Editor publishes the working copy as a new version, restores "
            "an earlier revision of it, or discards it. Requires artifact_viewer and "
            "artifact_content_and_design_separation. Off: the working copy routes answer 404 "
            "artifact_agnes_panel_disabled, edits cannot target a working copy, and existing working copies are "
            "kept unseen."
        ),
    ),
    Switch(
        name="better_search",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-03",
        config_keys=("features", "better_search"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Better artifact search: match any query word instead of all, snippets from the current version. "
            "With an embedding model under search.embeddings, also ranks by meaning over heading sections "
            "and falls back to word matching when the model is unavailable."
        ),
    ),
    Switch(
        name="artifact_static_previews",
        purpose="rollout",
        issue=5411,
        introduced="2026-10-23",
        config_keys=("features", "artifact_static_previews"),
        env_var="",
        kind="bool",
        default=True,
        default_on_since="2026-11-11",
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Artifacts grid shows each card as its stored cover image, or without one a page sheet with its "
            "title and summary (the generated cover image in the classic look), and loads no live preview. "
            "On by default since 2026-11-11. "
            "Off: a card without a stored cover renders a live preview of the artifact from the reader host."
        ),
    ),
    Switch(
        name="artifact_reader_parameters",
        purpose="rollout",
        issue=5400,
        introduced="2026-10-26",
        config_keys=("features", "artifact_reader_parameters"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A SQL entry in an artifact's queries.json may declare typed parameters (`parameters`, the certified "
            'query format, with relative date defaults and bounds such as `today` or `{"days_ago": 30}`) and use '
            "them as `$name` placeholders. The published snapshot binds the defaults, and a reader picks other "
            "values, such as a From/To range in `<agnes-time-filter>`, which re-runs the entry as a filtered run "
            "under the reader's own access in viewer mode or the artifact's data identity in shared mode, with the "
            "filtered-run cache, in-flight lease and budgets. "
            "Off: publishing an entry with `parameters` answers `422 feature_disabled`, existing entries still "
            "render with their defaults, a run with reader parameters answers `404 feature_disabled` and the "
            "data manifest leaves the parameters out, so the time filter hides."
        ),
    ),
    Switch(
        name="artifact_mcp_live_data",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-11",
        config_keys=("features", "artifact_mcp_live_data"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An artifact's queries.json may declare `fetches`: calls to MCP tools on the admin list "
            "`artifacts.mcp_fetch_tools` (read-only passthrough tools of sources with per-person sign-in), made as "
            'each reader with their own sign-in, whose rows a SQL query marked `"over": "fetches"` reads. '
            "Viewer data mode only: publishing fetches while the data mode is shared, or switching to shared while "
            "the head declares fetches, answers `409 fetch_needs_viewer_mode`. Off: publishing a bundle with "
            "fetches answers `422 fetches_disabled`, and a query over fetches is not run."
        ),
    ),
    Switch(
        name="artifact_comment_emails",
        purpose="rollout",
        issue=2982,
        introduced="2026-10-22",
        config_keys=("features", "artifact_comment_emails"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Artifact comment emails: a reply in a comment thread emails at once everyone who started or replied "
            "in that thread and can still read it, never the person who replied; a reply that also mentions "
            "someone sends them one email, the mention. Each person picks All, Mentions only or None on their "
            "profile (`/api/me/preferences/artifact-comment-emails`); None also stops the mention email. "
            "Off: only mentions send an email, as before, and the preference route answers "
            "`409 artifact_comment_emails_disabled`. Postgres only."
        ),
    ),
    Switch(
        name="artifact_viewer",
        purpose="rollout",
        issue=5318,
        introduced="2026-10-22",
        config_keys=("features", "artifact_viewer"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The artifact viewer: /artifacts/{id} becomes a full-page viewer (a slim bar, the artifact on the whole "
            "canvas, a toggled side panel, Present), Share opens one dialog for groups, people and who can open the "
            "link, and the Artifacts list offers Quick look (Space) and a one-question Watch. A card opens the "
            "artifact's page instead of a new tab. Off: the artifact page and list behave as before."
        ),
    ),
    Switch(
        name="artifact_comment_flow",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-05",
        config_keys=("features", "artifact_comment_flow"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Artifact comment flow on the review page: Cmd/Ctrl+C copies the selected passage while the focus "
            "stays in the comment field, a copy button sits next to the quoted passage, and selecting other text "
            "while a comment is half written keeps that comment on its passage and offers to move it; "
            "Cmd/Ctrl+Enter sends and Esc closes an empty comment box; the passage lock is on a computer, not on a phone; the reader menu shows the Open comments count. "
            "Off: selecting text replaces the passage as before and Cmd/Ctrl+C copies nothing from the document. "
            "Live, read per page load."
        ),
    ),
    Switch(
        name="artifact_recently_opened",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-12",
        config_keys=("features", "artifact_recently_opened"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Recently opened artifacts: each signed-in person's own history of the artifacts they opened in a "
            "browser (the reader page or the artifact page), visible only to that person through "
            "`GET /api/me/recent-artifacts`, `agnes artifact recent`, the `artifact_recent` assistant tool and "
            "the Recently opened tab of the Artifacts list. "
            "Kept for `retention.artifact_recent_opens_days` (90 days by default), shorter if the person chooses. "
            "Off: nothing is recorded and the list answers `404 recent_artifacts_disabled`; clearing the history, "
            "removing one entry and the retention setting keep working. Postgres only. Live, read per request."
        ),
    ),
    Switch(
        name="artifact_live_cursors",
        purpose="rollout",
        issue=7230,
        introduced="2026-11-11",
        config_keys=("features", "artifact_live_cursors"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Live cursors on artifact documents: signed-in readers of the same document version see each other's "
            "pointer and name, and the reader menu shows who is reading now. Each reader chooses once whether "
            "they are shown; an artifact's Editors can turn it off per artifact. Off: no cursor script, the "
            "presence endpoints answer 404 and open sockets close at the next re-check, at most 75 seconds later. "
            "Live, read per page load and per re-check."
        ),
    ),
    Switch(
        name="artifact_guests",
        purpose="rollout",
        issue=7431,
        introduced="2026-11-13",
        config_keys=("features", "artifact_guests"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Artifact guests: a person outside the organization, invited by email to one artifact, signs in on "
            "the reader host with a one-time code or link sent to that email and gets a guest session for that "
            "artifact only, never an Agnes account. Editors invite and manage guests in the artifact's Share "
            "dialog. Off: every guest sign-in page and form on the reader host and every guest management route "
            "answers 404, no code or invitation is sent and no guest session is accepted. Also needs "
            "`artifact_guests_enabled` and email delivery (SMTP). Postgres only. Live, read per request."
        ),
    ),
    Switch(
        name="artifact_guests_enabled",
        purpose="kill",
        config_keys=("features", "artifact_guests_enabled"),
        env_var="",
        kind="bool",
        default=True,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Emergency off for artifact guests. Off: every guest session and every unused sign-in code ends at "
            "once and stays ended when this is turned on again, guest sign-in pages answer 404 and no invitation "
            "is accepted; members are not affected. Only has an effect while `artifact_guests` is on. Live, read "
            "per request."
        ),
    ),
    Switch(
        name="artifact_embeds",
        purpose="rollout",
        issue=7082,
        introduced="2026-11-10",
        config_keys=("features", "artifact_embeds"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Embeds in artifact pages: a link marked `data-agnes-embed` in HTML, or `{embed}` right after a "
            "Markdown link, to YouTube, Vimeo, Loom or Figma "
            "shows as a card that plays in a window outside the page's sandbox (`GET /_embed/play` on the reader "
            "host, or a dialog in the Agnes app), and a marked Google Sheets or Docs link shows inline on pages "
            "without live data or form responses. Publishing a page with an embed the reader would only see as a "
            "link adds a `notices` entry to the publish response, and the web editor's link dialog offers Show "
            "as embed. Off: no helper script is added, the page "
            "policy is unchanged (no frames), `/_embed/play` answers 404, the Agnes app ignores play requests and "
            "no notices are returned; every marked link stays an ordinary link. Live, read per request; pages "
            "already open keep what they loaded."
        ),
    ),
    Switch(
        name="artifact_access_request_context",
        purpose="rollout",
        issue=7080,
        introduced="2026-11-10",
        config_keys=("features", "artifact_access_request_context"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Context on the artifact Request access page: before sending a request, a signed-in person sees who "
            "owns the artifact, who the request goes to (the owner, or the instance administrators when the owner "
            "cannot take requests) and when the artifact was last updated. Never the owner's email. "
            "Off: the page shows only the form. Live, read per request."
        ),
    ),
    Switch(
        name="artifact_quick_share",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-12",
        config_keys=("features", "artifact_quick_share"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Google-Docs-style sharing for artifacts. The artifact page's Share opens one dialog: pending access "
            "requests, add people and groups, everyone with access and their role, who can open the link, and Copy "
            "link. Answering an access request picks the role (Reader, Commenter or Editor), and the owner's request "
            "email links to a page that shares in one click as the role chosen in the email or declines. Off: Share "
            "jumps to the sharing section, approval grants Reader only (`422 level_not_available` for another role), "
            "the email links to the artifact page and `GET /api/artifacts/access-requests/{id}` answers 404. "
            "Live, read per request."
        ),
    ),
    Switch(
        name="artifact_watch_manager_events",
        purpose="rollout",
        issue=6602,
        introduced="2026-11-05",
        config_keys=("features", "artifact_watch_manager_events"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Read and Expiry events on a saved watch channel: whoever can manage the artifact (owner, Editors, admins) "
            "can subscribe "
            "a watch to `read` and `expiry` as well as `version` and `comment`, so one channel replaces a "
            "per-artifact owner webhook. Both are checked again at delivery: a watcher who no longer manages "
            "the artifact silently stops getting them. A URL channel gets an expiry reminder with the owner "
            "webhook's body and an agent channel runs its agent once with the reminder; reads arrive in the digest. "
            "Off: a watch takes `version` and `comment` only (`400 invalid_content` otherwise) and no read or "
            "expiry reaches a watch. Live, read per call. Postgres only."
        ),
    ),
    Switch(
        name="artifact_settings_redesign",
        purpose="rollout",
        issue=5318,
        introduced="2026-10-31",
        config_keys=("features", "artifact_settings_redesign"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Focused artifact settings with explicit saves and direct sharing. Final marks a completed creation "
            "phase while content, pages and Spaces remain editable. An opt-in final webhook can notify "
            "downstream processes of the current published version. Off preserves the existing layout and Final "
            "content protection. Read on every request."
        ),
    ),
    Switch(
        name="artifact_space_reader",
        purpose="rollout",
        issue=2982,
        introduced="2026-10-31",
        config_keys=("features", "artifact_space_reader"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Published Space reader: authored or generated homepages, cards, compact or list layout, "
            "optional breadcrumb navigation, HTML Pages, atomic curation and caller-filtered index reads. Requires artifact_knowledge_spaces. "
            "It also lets an Editor read the stored HTML of any artifact (`agnes artifact read --html`, MCP "
            '`artifact_read(representation="html")`); off, that read answers 404. '
            "Off preserves existing authored reading and stored content. Read on every request."
        ),
    ),
    Switch(
        name="artifact_space_map",
        purpose="rollout",
        issue=2982,
        introduced="2026-11-01",
        config_keys=("features", "artifact_space_map"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Space navigation trees and visual maps, with current location and each reader's access. "
            "Space readers can see direct member titles, including locked documents, but not locked descendants. "
            "Navigation metadata is available to authored scripts; contents and live data retain independent access checks. "
            "Requires Artifact knowledge for agents and published Spaces."
        ),
    ),
    Switch(
        name="artifact_knowledge_spaces",
        purpose="rollout",
        issue=2982,
        introduced="2026-10-28",
        config_keys=("features", "artifact_knowledge_spaces"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Artifacts as knowledge spaces: an agent reads everything it may see about one artifact in one call, "
            "the knowledge bundle (`GET /api/artifacts/{id}/knowledge`, MCP `artifact_knowledge`, "
            "`agnes artifact knowledge`): its metadata, the outline of the current version with character "
            "offsets, current decisions, open and recent comments, links, latest versions and live data queries, "
            "within a size budget that lists what it left out and how to read it. Later knowledge-space "
            "features ship behind the same switch. Off: the route answers `404 "
            "artifact_knowledge_spaces_disabled` and the MCP tool is hidden. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="confluence_import",
        purpose="rollout",
        issue=6640,
        introduced="2026-11-05",
        config_keys=("features", "confluence_import"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Confluence import with the page tree, original dates and Origin. The page tree lets an "
            "artifact's pages sit under one another: moving a page (`POST /api/artifacts/{id}/pages/{page}/move`, "
            "MCP `artifact_page_move`, `agnes artifact page move`) and creating a page under a parent. Off: move "
            "and create-with-parent answer `404 confluence_import_disabled`, the page list keeps its flat order, "
            "and an archive that needs the `page_tree` or `original_dates` capability is refused. Original dates: with it on, an imported artifact "
            "lists, sorts and shows its source dates; off, the system dates. Origin: with it on the Artifacts list filters by "
            "where an artifact came from; off, an explicit `origin` answers `404 confluence_import_disabled`. Stored trees are kept and every "
            "response stays complete. Requires artifact_knowledge_spaces for pages. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="usage_visible_to_everyone",
        purpose="rollout",
        issue=5376,
        introduced="2026-10-23",
        config_keys=("features", "usage_visible_to_everyone"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Adds `agnes_sessions_everyone` to the agnes-usage package: every signed-in person reads everyone's "
            "sessions there (one row per session: who, when it started and ended, active time, message and tool "
            "counts, main model and tokens), except the sessions their owner marked private, on `agnes query`, the "
            "MCP `query` tool, `/api/query`, its dry run, the table sample and the catalog. `agnes_sessions`, "
            "`agnes_telemetry`, `agnes_turns`, `agnes_llm_calls`, the audit log, issue reports, extraction and "
            "ingest runs and every transcript stay each person's own, and chat agents, channels and service "
            "accounts do not get the table. Who sees it at all is still the agnes-usage package grant. "
            "Off: the table is hidden and a query on it is refused."
        ),
    ),
    Switch(
        name="super_admin",
        purpose="rollout",
        issue=5252,
        introduced="2026-10-22",
        config_keys=("access", "super_admin_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="locked",
        editable=False,
        lock_reason=(
            "Turned on by the operator in instance.yaml next to access.super_admins; an admin must not be able "
            "to turn it on after pre-seeding the role or turn it off."
        ),
        description=(
            "Super admin mode: only a super admin (an email listed under `access.super_admins` in instance.yaml, "
            "or a member of the `Super Admin` group) changes who is an admin or a super admin, grants the "
            "Transcript access and Audit log access rights, and changes server configuration and system secrets; "
            "an admin without those rights no longer reads other people's transcripts or the audit trail of "
            "everyone. Applies only while at least one email is listed and the instance runs on Postgres; "
            "otherwise it behaves as off and `/api/health` reports why. Off: every check is today's admin check."
        ),
    ),
    Switch(
        name="quiet_telemetry",
        purpose="rollout",
        issue=5281,
        introduced="2026-10-22",
        config_keys=("features", "quiet_telemetry"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Quiet telemetry: a person who holds a telemetry token older than "
            "`session_telemetry.quiet_after_hours` (24 by default), had a Claude Code or Codex session "
            "uploaded in that time and from whom no session telemetry arrived in it is "
            "listed on the Telemetry admin page, by `agnes admin telemetry quiet` and the MCP tool "
            "`admin_telemetry_quiet`; the person sees when their telemetry last arrived in "
            "`agnes telemetry status` and the MCP tool `telemetry_status`. Off: `GET /api/admin/telemetry/quiet` "
            "and `GET /api/me/telemetry` answer 404, the section and both MCP tools are hidden. Postgres "
            "only. Read on every request."
        ),
    ),
    Switch(
        name="telemetry_off_notice",
        purpose="rollout",
        issue=6512,
        introduced="2026-11-04",
        config_keys=("features", "telemetry_off_notice"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Telemetry off notice: a person who holds no telemetry token and none of whose sessions received "
            "telemetry in the period shown sees on My activity that only sessions "
            "uploaded from their Agnes workspace are counted, with `agnes telemetry enable`; Adoption marks "
            "such people in its top users table and on their page; and `agnes update` records it so the "
            "session-start hook tells the person once per session when telemetry is off on the machine and "
            "the server does not require it. Off: the API fields are null, nothing is shown on the web, and "
            "the session notice stops after the next `agnes update`. Read on every request."
        ),
    ),
    Switch(
        name="mcp_source_instructions",
        purpose="rollout",
        issue=5623,
        introduced="2026-10-26",
        config_keys=("features", "mcp_source_instructions"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "MCP Source instructions: Agnes keeps the instructions an MCP Source's server sends when Agnes "
            "connects to it, and shows them on the source's admin page. Once an admin approves that text for "
            "a source, the model receives it, labelled as coming from that source, wherever the caller can "
            "see the source's tools: the Agnes MCP server (Claude Desktop, Claude Code, claude.ai), web chat "
            "and agent runs. Off: nothing is kept or delivered and `PUT "
            "/api/admin/mcp-sources/{source_id}/instructions` answers 404. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="telemetry_health",
        purpose="rollout",
        issue=5705,
        introduced="2026-10-27",
        config_keys=("features", "telemetry_health"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Session telemetry health: the Telemetry health admin page, `GET /api/admin/telemetry/health`, "
            "`agnes admin telemetry health` and the MCP tool `admin_telemetry_health` show whether the OTLP "
            "receiver refused requests in a period, how close its slots are to the limit, how far the usage "
            "reports are behind what was received, and who is covered (required people, new senders, sessions "
            "without an account, tokens the server refuses). The receiver counts every answer whatever this "
            "switch says, so the history exists when it is turned on. Off: the route answers 404 and the page, "
            "the command and the tool are hidden. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="worker_load_metrics",
        purpose="rollout",
        issue=7708,
        introduced="2026-11-18",
        config_keys=("features", "worker_load_metrics"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "API worker load metrics: every server process records, per minute, the request count, wall time "
            "and CPU time of each route, its event-loop lag and how long requests waited for a database "
            "connection, and keeps seven days of it. `GET /api/admin/telemetry/worker-load`, `agnes admin "
            "telemetry worker-load` and the MCP tool `admin_telemetry_worker_load` show the routes that use "
            "the most CPU and the state of each process. Off: nothing new is measured (minutes collected before are still written), the route "
            "answers 404, the command says the switch is off and the MCP tool is hidden. Each process rereads "
            "the switch every ten seconds, also while it is still writing earlier minutes. Rows are pruned "
            "after seven days whether the switch is on or off. Postgres only."
        ),
    ),
    Switch(
        name="agent_instruction_history",
        purpose="rollout",
        issue=4330,
        introduced="2026-10-25",
        config_keys=("features", "agent_instruction_history"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Instruction history: an agent's owner sees every earlier version of the agent's instructions (an "
            "Instruction Revision: who changed it, when, and how) in the Instruction history section of the "
            "/agents builder, on `agnes agent revisions` and on `/api/v1/agents/{id}/instruction-revisions`, "
            "and restores one as a new version; nothing is ever deleted. Revisions are recorded whether this is "
            "on or off, so turning it on shows the full history. Off: the section, the command and the routes "
            "are closed (`409 agent_instruction_history_disabled`). Postgres only."
        ),
    ),
    Switch(
        name="agnes_private_everywhere",
        purpose="rollout",
        issue=5625,
        introduced="2026-10-26",
        config_keys=("features", "agnes_private_everywhere"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Install `/agnes-private` in the Claude Code user configuration (`~/.claude/commands/`) so a "
            "person can mark a session private in any folder, and remove the copy in the Agnes workspace. "
            "Off: the command is installed in the workspace folder only, as before; a user-level copy "
            "installed while it was on stays, since every CLI profile shares that directory. Advertised to the CLI as the `agnes-private-everywhere` token of the "
            "`X-Agnes-Accepts` header; the CLI applies it on its next `agnes update`."
        ),
    ),
    Switch(
        name="telemetry_opt_in",
        purpose="rollout",
        issue=7766,
        introduced="2026-11-18",
        config_keys=("features", "telemetry_opt_in"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Let a person choose where live session telemetry is sent. `agnes telemetry enable --mode opt-in` "
            "keeps it off until AGNES_TELEMETRY=on, which `agnes telemetry on` writes for one folder or "
            "`agnes telemetry on --everywhere` for all; in the default mode AGNES_TELEMETRY=off keeps one folder "
            "or session out. A person whose group must send telemetry sends from every folder: the helper ignores AGNES_TELEMETRY and `on` / `off` refuse. Off: the CLI "
            "writes the telemetry header helper exactly as before and has no `on` or `off`. Advertised to the CLI "
            "as the `telemetry-opt-in` token of the `X-Agnes-Accepts` header; the CLI applies it on its next "
            "`agnes update`."
        ),
    ),
    Switch(
        name="grok_bot_skills",
        purpose="rollout",
        issue=6598,
        introduced="2026-11-05",
        config_keys=("features", "grok_bot_skills"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Rollout gate for Grok Bot. Shows the Grok Bot tile and its setup prompt under *Which agent are you using?* "
            "on Home and advertises the `grok-bot-skills` token of the `X-Agnes-Accepts` header. A Bot copies skills only "
            "when it was set up with the *Copy my skills into the Bot* option, which makes it opt itself in with "
            "`~/.agnes/grok-bot-skills`; for such a Bot `agnes update` copies the skills of the person's marketplace "
            "plugins into its skill folder (`~/agent-data/workflows/`), refreshes them on every run and removes the ones "
            "it wrote that the person no longer has. Any other Bot's skill folder is left alone. Off: no tile and "
            "nothing is written there."
        ),
    ),
    Switch(
        name="telemetry_honours_content_export",
        purpose="rollout",
        issue=4330,
        introduced="2026-11-05",
        config_keys=("features", "telemetry_honours_content_export"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Make `session_content_export: false` reach live session telemetry: a session started in a workspace "
            "with that policy is marked private as it starts, so the server erases its content and keeps its usage, "
            "and a group's telemetry requirement is still met. Sessions in other folders are unaffected, and content "
            "sent in the seconds before the mark is erased by it, not prevented. Off: the policy governs `agnes push` "
            "only, as before. Advertised to the CLI as the `telemetry-honours-content-export` token of the "
            "`X-Agnes-Accepts` header; the CLI applies it on its next `agnes update`."
        ),
    ),
    Switch(
        name="admin_pause_covers_reads",
        purpose="rollout",
        issue=5288,
        introduced="2026-10-26",
        config_keys=("features", "admin_pause_covers_reads"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Pausing admin mode also pauses the admin bypass of table access policies: an admin whose "
            "elevation is paused (the `agnes_elevation` cookie, or the `paused` instance default for a "
            "browser session) is filtered by every policy like an analyst, the same way a `surface='stack'` "
            "token already is, on `/api/query` and its dry run, `/api/v2/sample`, `/api/v2/scan`, "
            "`/api/v2/schema`, snapshots, the catalog preview and `GET /api/me/effective-access`; the "
            "same person also loses the full-surface admin reading of the usage tables, hidden data "
            "packages and other people's collections for that request, sees only the tables and "
            "marketplace plugins their groups reach, and holds decision rights only through their groups "
            "(every read path asks the one `admin_reach` decision). Bearer requests without a cookie "
            "and background jobs stay elevated. Admin pages, curation, the pause toggle and the admin "
            "policy preview endpoints do not follow the pause. Off: every path follows Admin "
            "membership and the credential surface alone. Read on every request."
        ),
    ),
    Switch(
        name="access_policy_remote_surfaces",
        purpose="rollout",
        issue=5288,
        introduced="2026-10-26",
        config_keys=("features", "access_policy_remote_surfaces"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Access policies on the quick-preview surfaces of a live (`query_mode='remote'`) table: the catalog's "
            "Preview data (`GET /api/v2/sample/{table}`) and `agnes snapshot create <table> --select/--where` "
            "(`POST /api/v2/scan`) read a policied BigQuery or Databricks table through the same policied "
            "execution `POST /api/query` and `--from-query` use (the policy transpiled and bound as query "
            "parameters, cost labels, quota, `row_scope`); a policied Snowflake or Keboola table previews "
            "through its server view with the policy applied; and `POST /api/v2/scan/estimate` prices a "
            "`from_query` statement instead of the whole table. Off: a non-admin's preview or snapshot of a "
            "policied live table is refused (`500 policy_error`, or `400 policy_unsupported_on_scan_engine` on "
            "Databricks) and the estimate ignores `from_query`, as before. Live, read on every request."
        ),
    ),
    Switch(
        name="admin_server_resources",
        purpose="rollout",
        issue=5778,
        introduced="2026-10-27",
        config_keys=("features", "admin_server_resources"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Server resources for admins: a card on the /admin dashboard with the data disk (used, free, a bar, "
            "graded by the disk guard's floor), the size of the synced extracts per source, memory (host and "
            "container limit) and CPU (cores, container quota, load), `GET /api/admin/dashboard/resources`, "
            '`agnes admin resources`, and a "Data disk almost full" row in Needs fixing when the disk is at or '
            "below twice the floor. Off: none of these exist and the route answers 404, as before. Live, read on "
            "every request."
        ),
    ),
    Switch(
        name="chat_merge_follow_ups",
        purpose="rollout",
        issue=5724,
        introduced="2026-10-27",
        config_keys=("features", "chat_merge_follow_ups_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "One answer to messages sent while the agent is answering: in the web chat, including agents' "
            "conversations and topics, a message that arrives during an answer shows as Waiting until the agent "
            "takes it at the next safe point (never in the middle of a tool call); the unfinished text disappears "
            "and the agent answers the earlier and the new messages together in one reply, with unrelated tasks "
            "in separate parts. On the native runner the answer is stopped and restarted, and its token usage is "
            "counted in the merged answer; on the Copilot harness the message joins the running answer. Scheduled "
            "and API turns never merge. Off: every message gets its own answer, one after another. Read on every "
            "message."
        ),
    ),
    Switch(
        name="inprocess_llm_runtime",
        purpose="rollout",
        issue=5658,
        introduced="2026-10-26",
        config_keys=("features", "inprocess_llm_runtime_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "In-process LLM runtime: the server's own LLM calls (the structured calls configured under `ai:` "
            "and the personal artifact agent's wakes) run through one provider-neutral runtime inside the Agnes "
            "process. On, `ai.provider` also accepts `google` (Gemini API) and `openai` (OpenAI API), both "
            "with the AI key, `vertex` serves Gemini models as well as Claude, and `personal_agent.model` may "
            "name a model that is not Claude, served by the `ai:` provider. Off: the existing Anthropic, "
            "Vertex and OpenAI-compatible clients run these calls and `google` and `openai` are refused. On, "
            "an agent's owner may also set its runtime to tools: its agent API, schedule, trigger and delegated "
            "runs then run in process with only its Agnes tools instead of a sandbox; off, such an agent runs "
            "in a sandbox and tools cannot be chosen. Chat and every other sandboxed run are unaffected. "
            "Read on every call. Turn on only once every API process and worker runs this release."
        ),
    ),
    Switch(
        name="llm_model_routing",
        purpose="rollout",
        issue=5973,
        introduced="2026-10-30",
        config_keys=("features", "llm_model_routing_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Per-task model routing. On, each server-side LLM call takes its model from `ai.routes` by "
            "workload and purpose, `ai.tiers` names the light, standard and heavy models, and `ai.cascades` "
            "reruns a failed structured answer once on a stronger model. On, `ai.prices` prices a model the "
            "built-in price table does not know, and an admin can preview what a route change would cost on the "
            "work's recorded tokens. On, `ai.providers` adds named AI providers next to the `ai:` one, each with "
            "the models it serves and its own key in the vault, and a routed model one of them lists runs there; "
            "saving one the instance does not use yet needs an acknowledgement. On, an agent run on the tools runtime "
            "may also be repeated in the background on other models (a shadow run) when `agent_review.shadow` "
            "sets a sample rate and a daily budget: the shadow run can only read, is never delivered or shown to "
            "the run's user, counts against no budget, its answer may first get a run review by a stronger model, "
            "and a judge model compares it with the real answer. The calls are in `llm_calls` under the "
            "`agent_review` workload and each comparison is a row of `agent_run_shadows`; shadow runs need the "
            "in-process LLM runtime. On, a super admin can replay a sample of stored conversation analyses on "
            "another model and compare the answers and the cost (`agnes admin telemetry route-compare`). "
            "Off: every call uses its feature's model setting or `ai.model`, as before, "
            "a model the price table does not know is priced at the default price, and no shadow run or route "
            "comparison starts. Read on every call and every run."
        ),
    ),
    Switch(
        name="chat_llm_gateway",
        purpose="rollout",
        issue=5973,
        introduced="2026-11-06",
        config_keys=("features", "chat_llm_gateway_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Chat through an LLM gateway the instance's owner runs. On, `chat.llm.provider: gateway` sends every "
            "chat completion and token count to the Anthropic-compatible address in `chat.llm.gateway.base_url`, "
            "whose host must be on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, with the gateway's own key from the vault "
            "(`agnes admin ai-key set --chat-gateway`). Chat titles and the other calls that use the chat "
            "credentials go there too, and nothing goes to Anthropic directly. Saving a gateway host the instance "
            "does not use yet needs an acknowledgement. It replaces `LLM_DISPATCHER_URL`, which logs a deprecation "
            "warning. Off: `chat.llm.provider: gateway` cannot be saved, the gateway key routes answer 404, and a "
            "gateway already set is refused from the next call (the next turn on the tools runtime) instead of "
            "falling back to Anthropic. Changing "
            "`chat.llm.provider` needs a restart; this switch, the gateway address and its key are read on every call."
        ),
    ),
    Switch(
        name="session_projection_incremental",
        purpose="rollout",
        issue=5359,
        introduced="2026-10-26",
        config_keys=("features", "session_projection_incremental"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Incremental session projection: the worker job that turns a Claude Code or Codex telemetry session "
            "into its usage rows (`usage_turns`, `usage_events`, `usage_session_summary`) re-reads only the events "
            "from 15 minutes before the newest one it already projected, carrying what came before in "
            "`client_session_projections`, instead of the whole session on every batch. The rows are the same as "
            "a full projection; a run falls back to the full projection whenever it cannot prove that, and every "
            "job result says which path it took and why (`projection`, `fallback`). Sessions with an uploaded "
            "transcript merged in project in full unless `session_projection_merged_incremental` is on. Off: every "
            "run projects the whole session, as before. Postgres only. Read on every job."
        ),
    ),
    Switch(
        name="session_projection_reattribution",
        purpose="rollout",
        issue=5359,
        introduced="2026-11-13",
        config_keys=("features", "session_projection_reattribution"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Marketplace changes without full re-projections: when the marketplace lookup changed since a "
            "session's projection checkpoint (a curated plugin added, a store entity approved, hidden or "
            "archived), the incremental projection re-resolves `source` and `ref_id` of the session's stored "
            "`usage_events` rows in place and stays incremental, instead of projecting the whole session again. "
            "The rows are the same as a full projection. Each job result carries `reattributed`, the number of "
            "stored rows it re-attributed in place (0 on a full run, which rewrites every row). Needs "
            "`session_projection_incremental`. Off: a lookup change makes the next run of "
            "every session a full one, as before. Postgres only. Read on every job."
        ),
    ),
    Switch(
        name="session_projection_merged_incremental",
        purpose="rollout",
        issue=5359,
        introduced="2026-11-13",
        config_keys=("features", "session_projection_merged_incremental"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Incremental projection for sessions with an uploaded transcript merged in: such a session keeps a "
            "projection checkpoint, carrying the working directory of each agent, so the telemetry batches after "
            "an upload are projected incrementally. A run falls back to the full projection while the "
            "transcript's own events are still inside the window (`fallback` `file_window`); each upload is one "
            "full run. Needs `session_projection_incremental`. Off: these sessions always project in full "
            "(`fallback` `merged_upload`), as before. Postgres only. Read on every job."
        ),
    ),
    Switch(
        name="chat_tool_search",
        purpose="rollout",
        issue=5755,
        introduced="2026-10-27",
        config_keys=("features", "chat_tool_search"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Tool search in the docker chat sandbox: the agent's MCP tool definitions are no longer all sent "
            "to the model on every call. The agent sees the tool names and loads a tool's full definition "
            "with `ToolSearch` when it needs it, so every model call carries fewer input tokens. The data "
            "tools (`catalog`, `schema`, `describe`, `query`, `get_semantic_context`, `metric_get`), `whoami`, "
            "the posting and task tools, and any tool named in `chat.tool_search_always_load` stay loaded on "
            "the `agnes-foundation` server, and the sandbox workspace prompt tells the agent to prefer those "
            "data tools over the `agnes` CLI. Off: every tool definition is sent on every call, as before. "
            "Read by the chat manager at each session spawn and by the foundation MCP server on every tool "
            "listing; a running session keeps the mode it started with."
        ),
    ),
    Switch(
        name="facts_exclude_paths",
        purpose="rollout",
        issue=5803,
        introduced="2026-10-27",
        config_keys=("features", "facts_exclude_paths"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Fact-extraction path exclusions: a SharePoint connection's `exclude_paths` (case-insensitive "
            "globs, set with `agnes admin sharepoint facts-config --exclude-path`) keeps matching documents "
            "out of every facts-extraction pass, counted as `docs_skipped_excluded`, and "
            "`agnes admin sharepoint facts-prune-excluded` removes the claims those documents already "
            "contributed, then sweeps the nodes and edges left without evidence. Off: the setting is "
            "refused, ignored if already stored, and the prune route answers 404. Live, read on every call."
        ),
    ),
    Switch(
        name="facts_extract_since",
        purpose="rollout",
        issue=7126,
        introduced="2026-11-10",
        config_keys=("features", "facts_extract_since"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "A start date for fact extraction: a SharePoint connection's `extract_since` (YYYY-MM-DD, set "
            "with `agnes admin sharepoint facts-config --extract-since`) keeps documents last changed in "
            "SharePoint before that date out of every facts-extraction pass, counted as "
            "`docs_skipped_before_since`, and out of the pending count. Documents named in a trial run are "
            "still read. Clearing the date makes the older documents pending again. Off: the setting is "
            "refused and ignored if already stored. Live, read on every call."
        ),
    ),
    Switch(
        name="otlp_store_first",
        purpose="rollout",
        issue=5705,
        introduced="2026-10-27",
        config_keys=("features", "otlp_store_first"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Store-first session telemetry ingest: `POST /api/otlp/v1/logs` and `/traces` authenticate, bound the "
            "size, store the batch in the database inbox with a synchronous commit and answer `200`; the "
            "worker's own `ingest` lane then decodes it and does the session, event and owner work within "
            "seconds. A batch is no longer refused or timed out because that work is slow, and one that "
            "cannot be decoded is answered `200` too and kept as failed for seven days. The receiver answers "
            "`503` with `Retry-After: 1` while the inbox holds more than its limit (512 MiB by default, `session_telemetry.inbox_limit_mib`) of unprocessed batches, or when the "
            "database does not answer in time. "
            "`GET /api/admin/telemetry/ingest` (`agnes admin telemetry ingest-status`, MCP "
            "`admin_telemetry_ingest_status`) shows the inbox depth, the oldest waiting batch and failed "
            "batches by reason. Off: each request does the session work itself, as before; the worker keeps "
            "emptying whatever is still in the inbox, so turning it off strands nothing. Needs the `ingest` "
            "worker lane, which is on by default. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="otlp_grouped_drain",
        purpose="rollout",
        issue=5705,
        introduced="2026-11-05",
        config_keys=("features", "otlp_grouped_drain"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Grouped telemetry inbox processing: each `ingest` worker slot claims up to 32 waiting batches, "
            "decodes them outside the database transaction and stores them in one transaction with a fixed "
            "number of set-based statements, instead of one transaction and about thirty statements per batch. "
            "Sessions, events, owners, private marks and raw batch copies come out as when the batches are "
            "processed one by one in received order; a session's revision moves once per group. A batch tried "
            "before, or one that cannot be decoded, is processed on its own in its place among the others, and "
            "a group that fails is tried once more or its batches are processed one by one. Off: one batch per "
            "transaction, as before. Needs `otlp_store_first` to have filled the inbox. Postgres only. Read on "
            "every claim."
        ),
    ),
    Switch(
        name="knowledge_repository_capture",
        purpose="rollout",
        issue=5117,
        introduced="2026-10-28",
        config_keys=("features", "knowledge_repository_capture"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "After each push Agnes reads a person's changed entity, topic, project and source pages (never the "
            "daily action-item files) into their own personal notes, at most "
            "`knowledge_repository.capture_max_per_run` (default 5) per push, each citing its page and commit; a "
            "model check refuses a note about someone else, and each note is saved or waits by the person's own "
            "memory setting. `agnes knowledge-repo capture backfill` reads the rest, ten pages a job. A note whose "
            "page is deleted, moves under a Local-Only Path or no longer says it is retired. "
            "Personal notes drawn from a person's Personal Knowledge Repository reach only conversations that "
            "are theirs alone, on their default agent or an agent they own, whose origin is the person's own "
            "chat or own token. The first such note a conversation would receive makes it "
            "private, as a repository read does, so it is withheld from admin transcript routes and kept out of "
            "OTLP content export; a conversation that cannot be made private, a Slack direct message, a scheduled run, "
            "a shared agent and an agent's own notes receive none, and the laptop copy (`agnes pull`) never carries one. "
            "They get their own part of the person's share of the memory budget, `memory.rules_share_repository`, "
            "plus whatever the person's typed notes leave unused, so they never crowd out what the person typed. Needs "
            "`knowledge_repository` and chat user memory. Off: nothing is read from repositories, no such note is "
            "delivered anywhere and the capture routes answer 404; notes already saved stay on the person's notes "
            "page, except that for a person who has such notes each push still retires a note whose page was "
            "deleted or moved under a Local-Only Path and pins a note whose page turned private, reading no page "
            "text, so turning the switch back on revives none. Postgres only. "
            "Read on every call."
        ),
    ),
    Switch(
        name="knowledge_repository_sharing",
        purpose="rollout",
        issue=5117,
        introduced="2026-11-01",
        config_keys=("features", "knowledge_repository_sharing"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Shared Areas: a person reads the notes other people share with them from their Personal Knowledge "
            "Repositories (shared_with_me, shared_knowledge_search, shared_knowledge_read, `agnes knowledge-repo "
            "shared`). The owner marks what is shared in their own Scout vault; Agnes reads that from each pushed "
            "commit and checks it, with the reader's and the owner's account and group membership, on every read. "
            "A note is shared only with the people and Agnes groups it names, never the whole organisation, and "
            "never because of a role. Inside chat only in a conversation that is the reader's alone, which the "
            "first shared read makes private. Every read and every search hit is recorded for the owner, never "
            "the reader's search text. Off: the routes answer 404 and the tools are not listed. Needs "
            "`knowledge_repository`. Postgres only. Read on every call."
        ),
    ),
    Switch(
        name="connection_agent_tool_grants",
        purpose="rollout",
        issue=4330,
        introduced="2026-10-28",
        config_keys=("features", "connection_agent_tool_grants"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Library and a connection's page tell an admin which of a connection's tools the agents they "
            "create can use. An admin may call every tool, in their own default chat too, but a named agent runs "
            "under its owner's group grants, so a tool granted to none of the admin's groups never reaches its "
            "chats. On: the run-start tool check lists those tools as unavailable with the reason; each tool in "
            "`GET /api/mcp/passthrough/sources/{id}` and the Library's connection detail carries `agents_allowed` "
            "and `agents_refusal`; the Library row counts the tools agents the admin creates get; and the "
            'connection page marks the rest "Not granted to your groups" or "Writes not allowed" with the '
            "fix. Off: an admin sees every tool as usable by their agents, as before. Read on every request."
        ),
    ),
    Switch(
        name="cant_answer_reports",
        purpose="rollout",
        issue=5589,
        introduced="2026-10-25",
        config_keys=("features", "cant_answer_reports"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Can't-Answer Reports: an agent that cannot answer because data or a definition is missing files "
            "a report with the MCP tool `report_cant_answer` (also `agnes report cant-answer` and "
            "`POST /api/cant-answer-reports`). Missing data becomes a Data Request, one per missing thing, "
            "which every admin sees in their Inbox under Needs you and on the Data requests tab of the "
            "Improvement page; a missing definition goes to the semantic-layer report queue. Off: the tool "
            "and the admin MCP tools are hidden, the routes answer 404 and the tab is not shown; stored "
            "requests are kept. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="data_request_source_hints",
        purpose="rollout",
        issue=7774,
        introduced="2026-11-18",
        config_keys=("features", "data_request_source_hints"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Data Requests carry where the person said the data lives and track the work until it is added. "
            "A Can't-Answer Report takes an optional `source_hint` (the system, the schema or table, the report "
            "or dashboard that already uses the data, and the person's own words that say so, left out for a "
            "private conversation); each Data Request lists the hints of its reports, and its Inbox notice names "
            "where to look. An admin can mark an open request in progress "
            "(`POST /api/admin/data-requests/{id}/start`, `agnes admin data-request start`, MCP "
            "`data_request_start`), which the people who reported it see on their own reports. Needs "
            "`cant_answer_reports`. Off: a `source_hint` is ignored, stored hints are not shown, `/start` "
            "answers 409, the MCP tool is hidden and a request in progress reads as open. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="table_retirement",
        purpose="rollout",
        issue=5869,
        introduced="2026-10-28",
        config_keys=("features", "table_retirement"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Retired tables: an admin marks a registered table retired, optionally naming the table that "
            "replaces it and a short note (`agnes admin update-table <id> --retire --replaced-by <id> "
            "--retired-note ...`, `PUT /api/admin/registry/{id}`, or the table's Edit panel). Every read of a "
            "retired table (query, describe, sample, scan, download, catalog detail, MCP) then answers "
            "\"Table '<id>' was retired\" with its successor, named only to a caller who can read the "
            'successor, and the note, instead of "not in your stack". Admins reading with full access keep '
            "reading it so they can compare it with its successor. The catalog hides a retired table from "
            "everyone else, labels it for admins, and its successor lists what it replaces. Off: marks are "
            "kept but ignored, and setting one answers 404. Postgres only. Live: cached for up to five minutes and "
            "cleared when the setting is saved or a table is edited."
        ),
    ),
    Switch(
        name="graph_merge_tools",
        purpose="rollout",
        issue=6288,
        introduced="2026-11-02",
        config_keys=("features", "graph_merge_tools"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Admin tools for repairing the Knowledge Graph by hand: apply a reviewed list of duplicate Node merges, "
            "list past merges, undo one, and separate evidence that extraction fused onto one Node. A merge keeps "
            "every relationship and its evidence, and a reader still sees only what their collections allow. Off: "
            "the routes answer 404; past merges stay recorded. Postgres only."
        ),
    ),
    Switch(
        name="graph_write_time_resolution",
        purpose="rollout",
        issue=7212,
        introduced="2026-11-11",
        config_keys=("features", "graph_write_time_resolution"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A name extraction writes joins the Knowledge Graph Node it clearly belongs to instead of starting a "
            "duplicate: the same name once legal forms are dropped, a shared Identifying Attribute, a stated "
            "former name, or a person's initial when only one person matches. Under graph.visibility_mode "
            "any_evidence it joins across collections; under all_evidence it joins only a Node whose evidence is "
            "in the same collections. Anything less certain becomes a Graph Review Item. Reviewed merges and "
            "separations are remembered by name, so re-extraction keeps them. "
            "Off: every new name starts its own Node, as before. Postgres only."
        ),
    ),
    Switch(
        name="graph_auto_reconcile",
        purpose="rollout",
        issue=7212,
        introduced="2026-11-11",
        config_keys=("features", "graph_auto_reconcile"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "After each extraction batch, merges existing Knowledge Graph Nodes that the same rules now show are "
            "one Entity, for example when a product's SKU arrives after both its names were written. At most 50 "
            "merges a batch, each a Node Merge an admin can undo; the rest, any pair kept apart, and under "
            "graph.visibility_mode all_evidence any pair across different collections, become Graph Review "
            "Items. It works without "
            "graph_write_time_resolution too: names are then recorded but not joined as they arrive. Off: such Nodes "
            "stay separate. Postgres only."
        ),
    ),
    Switch(
        name="agent_git_github_app",
        purpose="rollout",
        issue=2762,
        introduced="2026-11-03",
        config_keys=("features", "agent_git_github_app"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An agent's git credential can be a GitHub App instead of a token: the owner stores the App's "
            "private key with its App ID and installation ID, and the git broker mints a one-hour installation "
            "token per request, limited to the one repository and to `contents: write`. Commits the agent pushes "
            "are attributed to the App, and no long-lived token is stored. Off: storing such a credential answers "
            "409, the broker refuses a stored one with `git_github_app_disabled`, and token credentials work as "
            "before. Postgres only."
        ),
    ),
    Switch(
        name="scout_runtime",
        purpose="rollout",
        issue=5117,
        introduced="2026-10-23",
        config_keys=("features", "scout_runtime"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Scout Runs in the native sandbox (`chat.provider: docker`): a conversation or run of an agent the "
            "person owns clones and pushes their own Personal Knowledge Repository through the sandbox repository "
            "route, with no credential in the sandbox. The server takes the Repository Writer Lease for the run "
            "(`agnes:<run id>`), renews it while the sandbox is live and gives it up when the run ends; a run "
            "holding the lease is not respawned after a sandbox crash. A Slack DM conversation, which reads only "
            "non-private notes, cannot clone. An agent's execution profile may set "
            "`max_run_minutes`, up to `agents.execution.max_run_minutes_ceiling`. Needs `knowledge_repository`. "
            "Off: the route answers 404, the sandbox is not told about it, and a saved `max_run_minutes` is kept "
            "but ignored. Postgres only."
        ),
    ),
    Switch(
        name="memory_promotion",
        purpose="rollout",
        issue=3258,
        introduced="2026-10-21",
        config_keys=("memory", "promotion_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Suggest for everyone on an active memory note: Agnes drafts a generalised statement, the note's "
            "owner edits and submits it, and only that statement reaches the organisation's reviewers, linked "
            "back to the note privately. Owners see the outcome on the note and can withdraw while it waits. "
            "Off: the promote and draft actions answer 404; withdraw still takes back a suggestion already "
            "sent, and promotions already submitted keep settling. Needs corporate memory and session "
            "analysis. Postgres only. Read on every request."
        ),
    ),
    Switch(
        name="library_upload_scan_ocr",
        purpose="rollout",
        issue=6418,
        introduced="2026-11-03",
        config_keys=("features", "library_upload_scan_ocr"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Scan OCR for files uploaded to a collection: a PDF with no text layer (page images only) is "
            "transcribed by the vision model, with the same settings, triage and cost gate as a SharePoint "
            "crawl, when `extraction.scan_ocr.enabled` is on too. A transcription that fails leaves the file "
            "in Needs review with the reason. Off, or with scan OCR off: such a PDF is rejected as a scan, as "
            "before. Read on every upload."
        ),
    ),
    Switch(
        name="graph_source_anchors",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-04",
        config_keys=("graph", "source_anchors"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Graph claims evidenced by a Source Record (such as an artifact, a table or a metric) instead of a Document: on every "
            "read, the source's own access rule decides whether the caller may use the claim. Off, or while "
            "`sharepoint_read_model` is `document` and `graph_source_anchors_document_mode` is off: no such claim "
            "can be written, and any already written are hidden from everyone, admins included. Graph reads run "
            "unchanged until the first one exists."
        ),
    ),
    Switch(
        name="graph_source_anchors_document_mode",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-05",
        config_keys=("graph", "source_anchors_document_mode"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Lets `graph_source_anchors` work while `sharepoint_read_model` is `document`: claims evidenced by a "
            "Source Record are read there too, each source asking its own access rule on every read, and a graph read "
            "of one relationship type starts from that type's own edges so it fits the time limit. Needs "
            "`graph_source_anchors` on too. Off: in document mode no such claim can be written and any already "
            "written are hidden from everyone. Turn it on only once a release has the faster document-mode facets "
            "and type map: before it, those reads time out for readers who can open half or more of the documents, "
            "and the Knowledge Map fails for them. Read on every graph read."
        ),
    ),
    Switch(
        name="graph_type_first_edges",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-05",
        config_keys=("graph", "type_first_edges"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "While `sharepoint_read_model` is `document`, a graph read of one relationship type that names no node "
            "starts from that type's own edges and checks endpoints only on edges the caller can see. It returns "
            "exactly what it did before. It keeps a read under the time limit when the caller can see only a few "
            "edges of a large type, but makes a read of a large type the caller mostly can see a few seconds "
            "slower. Off: the read runs as before. Collection mode is unaffected. Read on every graph read."
        ),
    ),
    Switch(
        name="graph_exact_answers",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-05",
        config_keys=("graph", "exact_answers"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Exact counts, sums, averages, medians, minimums and maximums over the graph, computed only over what the "
            "caller can read: `POST /api/graph/aggregate`, `agnes graph aggregate` and the `graph_aggregate` tool. "
            "Off: all three answer as if they don't exist. While `sharepoint_read_model` is `document` they refuse, "
            "because that mode's timing hasn't been measured."
        ),
    ),
    Switch(
        name="graph_typed_values",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-18",
        config_keys=("graph", "typed_values"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Typed graph values: attributes the ontology declares `number`, `integer`, `date` or `datetime` are also "
            "stored parsed when a fact is written, and `list: true` attributes written as JSON arrays are stored as "
            "items. `graph_search` and `graph_aggregate` (REST, CLI, MCP) then take `before`/`after` for dates and "
            "`contains` for list items, and compare declared numbers by their parsed value. Values in different "
            "units are never added together. Off: nothing is parsed, exact answers refuse the new ops, and search reads "
            "such a value as a plain equality, as before. Facts written "
            "before it was turned on need `scripts/graph/rebuild_typed_values.py` once. Read on every graph read."
        ),
    ),
    Switch(
        name="graph_document_status",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-12",
        config_keys=("graph", "document_status"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Mark facts from a draft document as provisional. Every claim keeps its document's status, taken from "
            "the status the source reports, the document's own node in the graph, or the document's opening lines "
            "and file name. Graph reads show which "
            "values are provisional and prefer a final value over a provisional one; exact answers leave provisional "
            "values out and say how many, unless the caller asks to include them. Which statuses count as "
            "provisional is `graph.provisional_document_statuses`. Off: reads ignore document status. Read on every "
            "graph read."
        ),
    ),
    Switch(
        name="graph_record_route",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-04",
        config_keys=("graph", "record_route"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Fill the graph from Source Records with no LLM call: an hourly sweep writes tables, metrics and "
            "artifacts as claims, including which artifact uses which table or metric and which metric is computed "
            "from which table. Needs `graph_source_anchors` on too. Off: the sweep does nothing and what it wrote "
            "stays, read under `graph_source_anchors`."
        ),
    ),
    Switch(
        name="graph_record_skills_memory",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-05",
        config_keys=("graph", "record_skills_memory"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Add skills and organisational memory to the Record Route: the sweep writes them as claims, with which "
            "tables and metrics each one mentions, and each read asks the skill's or the item's own access rule. "
            "Personal memory and chats never enter. Needs `graph_record_route` and `graph_source_anchors` on too. "
            "Off: the sweep skips both kinds and what it wrote is hidden from everyone. Once any such record exists, "
            "an admin's reads keep their fast path only for document evidence (not in all-evidence mode, where a large "
            "graph can pass the time limit), and corrections and ingest reports narrow to what the admin can read. "
            "Turning it off does not undo that "
            "until `agnes admin graph records remove` has run for both kinds."
        ),
    ),
    Switch(
        name="graph_record_organisations",
        purpose="rollout",
        issue=6500,
        introduced="2026-11-07",
        config_keys=("graph", "record_organisations"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Add Organisations to the Record Route from the Entity List an admin names in "
            "`graph.organisation_list_table`: each row becomes one Organisation keyed by its id, so two rows with the "
            "same name stay apart, and a skill or organisational memory item that names exactly one row is linked to "
            "it. A name that matches two rows links to neither and goes on the review list. Only the id and name "
            "columns are read, with no LLM call. A caller sees these Organisations only if they may read the list "
            "table; while the table carries an access policy or is internal, nobody does and the next sweep removes "
            "them. Needs `graph_record_route` and `graph_source_anchors` on too. Off: the sweep skips the list and "
            "what it wrote is hidden from everyone."
        ),
    ),
    Switch(
        name="everyone_plugins_automatic",
        purpose="rollout",
        issue=6669,
        introduced="2026-11-05",
        config_keys=("features", "everyone_plugins_automatic"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A marketplace plugin granted to Everyone is in every account's stack, so the agents of every account "
            "(a Grok Bot, Claude Code) get it without the person turning on Agents use it in the Library. A grant to "
            "any narrower group keeps the opt-in. Off: a plugin granted to Everyone at the Optional tier waits for "
            "each person to add it, as before. Read on every request."
        ),
    ),
    Switch(
        name="slack_rich_replies",
        purpose="rollout",
        issue=6814,
        introduced="2026-11-07",
        config_keys=("features", "slack_rich_replies"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Agnes answers in Slack as native cards: headings, label and value fields, a searchable data table, "
            "charts as images (Slack's own charts while the reply is written or without the files:write scope) and "
            "the suggested next steps as buttons that send the step as the next message. The reply appears as the "
            "agent writes it and is updated in place, and the card keeps only the final answer. Off: a reply is "
            "posted once, as plain text. Read on every reply."
        ),
    ),
    Switch(
        name="mcp_display_names",
        purpose="rollout",
        issue=6907,
        introduced="2026-11-08",
        config_keys=("features", "mcp_display_names"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "An MCP source has a display name people see (free text such as Keboola CRM) apart from its technical "
            "name. Adding a source asks only for the display name and derives the technical name from it, with a "
            "number added when it is taken; the technical name cannot be changed in the web app afterwards, and "
            "renaming the display name never changes it. Off: the technical name is the source's only name, typed "
            "by hand. Read on every request."
        ),
    ),
    Switch(
        name="sharepoint_parent_scope_proposal",
        purpose="rollout",
        issue=7031,
        introduced="2026-11-09",
        config_keys=("features", "sharepoint_parent_scope_proposal"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "When three or more, and at least half, of one SharePoint folder's subfolders are scopes, Agnes suggests "
            "the parent folder as the scope instead, since a scope on the parent also covers subfolders created "
            "later. The connect flow's Scope step shows the suggestion with a button that swaps the scopes, and a "
            "bulk scope add returns it as parent_scope_proposals. Nothing is confirmed automatically. Off: no "
            "suggestion. Read on every request."
        ),
    ),
    Switch(
        name="synced_row_rules",
        purpose="rollout",
        issue=7051,
        introduced="2026-11-10",
        config_keys=("features", "synced_row_rules"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A table's access rule may compare CURRENT_TIMESTAMP with a zoned instant "
            "(CURRENT_TIMESTAMP < TIMESTAMPTZ '...+00:00'), so a rule nobody renewed returns 0 rows after its "
            "bound. Off, saving such a rule is refused; a rule already stored keeps working. Read on every request."
        ),
    ),
    Switch(
        name="owned_groups",
        purpose="rollout",
        issue=7163,
        introduced="2026-11-11",
        config_keys=("features", "owned_groups"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "A group can be created owned by an admin or by a service account with the write:own-groups job "
            "right; its creator is its owner and the only one who changes it. Another admin changes it only with "
            "confirm_owned=true (a confirm in the web, --force in the CLI); directory syncs never adopt or "
            "write it. Off: no new owned group, /api/own-groups answers 409; existing ones keep their owner. "
            "Read on every request."
        ),
    ),
    Switch(
        name="service_accounts_v2",
        purpose="rollout",
        issue=7052,
        introduced="2026-11-10",
        config_keys=("features", "service_accounts_v2"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Service accounts for automations: an admin names an owner group and a purpose for a service account, "
            "a new service account gets its own group `svc:<slug>` with itself as the only member, a service "
            "account can hold only data packages, collections and the files in them, MCP servers and artifacts "
            "(adding it to a group with any other right, or granting such a right to a group it is in, is refused "
            "with `409 service_account_right_forbidden`), and `GET /api/admin/service-accounts/{id}` and "
            "`agnes admin service-account show` list its owner, groups, grants and tokens. An admin may also mint "
            "a token with token scopes (`read:data`) that narrow it to the routes they admit; a service-account "
            "token minted without an expiry lasts `service_accounts.default_token_ttl_days`, and the daily "
            "`service-account-token-expiry` job gives every admin one inbox item "
            "`service_accounts.expiry_warning_days` before a token expires. Off: owner group, purpose and token "
            "scopes are refused with `409 service_accounts_v2_disabled`, no group is created, any right may be "
            "granted to a group with a service account in it, the detail route answers the same 409, tokens "
            "default to 90 days and no expiry warning is raised; scopes already on a token are enforced either "
            "way. Turning it on does not re-check the memberships and grants a service account acquired while it "
            "was off: an admin reviews them with `agnes admin service-account show`. Postgres only. Read on every "
            "request."
        ),
    ),
    Switch(
        name="data_app_service_identity",
        purpose="rollout",
        issue=7065,
        introduced="2026-11-10",
        config_keys=("features", "data_app_service_identity"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Service apps: an admin binds a hosted app to a service account with `PATCH /api/data-apps/{slug}` "
            "`data_identity: service_account:<id or slug>` (`agnes app set-identity`, MCP "
            "`data_app_set_data_identity`, the app's page). The app's runtime token and its container's git "
            "credential then belong to the account, so its code reads with the account's grants; unbinding, "
            "deleting the app or deactivating the account revokes them. Only an admin binds or unbinds "
            "(`403 data_identity_admin_only`); an unknown or inactive account answers `422 service_account_unknown`. "
            "A draft of a bound app reads as its owner. Off: binding answers `409 data_app_service_identity_disabled`; "
            "an app already bound keeps running as its account and an admin can still unbind it. Postgres only. "
            "Read on every request."
        ),
    ),
    Switch(
        name="memory_check_recovery",
        purpose="rollout",
        issue=7102,
        introduced="2026-11-10",
        config_keys=("features", "memory_check_recovery"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Memory checks recover proposals that would otherwise wait for ever. A proposal whose checks ran out "
            "of the daily check budget is queued again once today's budget has room for it, the one that waited "
            "longest first and only as many as the remaining budget covers; its budget-stopped runs no longer "
            "count toward the re-run limit, and after running out on 7 separate UTC days it goes to a person "
            "instead. An open proposal with no checks and nothing queued is queued once more, then goes to a "
            "person. An update whose statement is the same as the item's current one is not proposed; the one a "
            "failing re-check files says the item's check stopped passing, names the check and links to the item. "
            "Loop health counts what is still open the "
            "same way Review does and shows what waits on a person and what is stuck, with the oldest age. Off: "
            "as before. Postgres only. Live, read on every check run and request."
        ),
    ),
    Switch(
        name="data_app_jobs",
        purpose="rollout",
        issue=7140,
        introduced="2026-11-11",
        config_keys=("features", "data_app_jobs"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "App jobs: a hosted app's `agnes-config/jobs.json` declares commands that run on a schedule (an "
            "interval of at least 5 minutes, daily times, a cron expression, or `manual` for a job run only by "
            "hand), each in a one-off container started from the app's deployed code with the app's secrets and "
            "network limits and a token minted for that run only. An app bound to a service account runs its jobs "
            "as the account; any other app runs them as its owner. Every minute the `data-app-jobs-due` job starts the jobs that are due, records each "
            "run's state, exit code, last line and the end of its output, and stops a run past its `timeout_s`. The "
            "app's owner, Collaborators and admins list the jobs and their runs and start one by hand (`agnes app "
            "jobs`, MCP `data_app_job_run`). Off: no new run starts and starting one answers `409 "
            "data_app_jobs_disabled`, but runs already running are still recorded, stopped at their time limit and "
            "their containers and tokens removed; a deploy still reads and stores the file. Postgres only. Read on "
            "every request."
        ),
    ),
    Switch(
        name="keboola_export_full_refresh",
        purpose="rollout",
        issue=7273,
        introduced="2026-11-12",
        config_keys=("features", "keboola_export_full_refresh"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Keboola local tables read through the Storage API export: a full refresh of a `local` Keboola table "
            "(not incremental or partitioned) downloads the table as a parquet export, the same path `materialized` "
            "tables use, instead of reading it row by row through the DuckDB Keboola extension, so a table of tens "
            "of millions of rows syncs in minutes instead of hitting the extractor timeout. If the export fails the "
            "extension is tried; a table with row filters (`where_filters`) also goes through the parquet export "
            "and is no longer loaded into memory whole. A Keboola full-refresh table with a bucket and no row filters "
            "registered without a query mode (REST, CLI, MCP) becomes `materialized`, as the Add data source wizard and the "
            "Register panel already send. Off: as before. Read when each credential group of a sync starts extracting, and on every registration."
        ),
    ),
    Switch(
        name="ai_settings_redesign",
        purpose="rollout",
        issue=7316,
        introduced="2026-11-12",
        config_keys=("features", "ai_settings_redesign"),
        env_var="",
        kind="bool",
        default=True,
        default_on_since="2026-11-19",
        effect="live",
        category="product",
        editable=True,
        description=(
            "AI providers in one list: the AI area of `/admin/server-config` shows every AI provider of the instance "
            "as one list (the main provider from `ai.provider`, each named provider in `ai.providers`, and chat's "
            "provider from `chat.llm.provider` while chat is on), each with its kind, models, whether its key is "
            "stored and what uses it, and adds and edits providers through forms instead of the raw `ai.provider`, "
            "`ai.base_url`, `ai.vertex.project_id`, `ai.vertex.region` and `ai.providers` fields. "
            "Under the list, the model `ai.model` reads as the model for Agnes's own work, and on the Copilot chat "
            "engine the chat models move there from the Server area as pickers (`chat.copilot.conversation`, `work` "
            "and `routing.*` models and efforts, `chat.copilot.choice.models`, the `copilot_model_providers` and "
            "`copilot_model_choice` switches), offering only the models chat can run and showing the others "
            "disabled with the switch to turn on; on the other engines one line says where chat's model is set. "
            "The area's summary names what Agnes's own work and chat run on. "
            "The list also lets chat use the main provider: **Use the main provider** saves `chat.llm.provider: "
            "main` (chat's Claude calls then go to an Anthropic or Vertex main provider with its key or its "
            "`ai.vertex` project, from chat's next call) and **Give chat its own provider** unsets it; saving `main` "
            "is refused while this switch is off (`chat_main_provider_switch_off`), turning this switch off while "
            "`chat.llm.provider` is `main` is refused with the same code, and with the switch off chat does not "
            "start on `main`. "
            "`GET /api/admin/server-config/overview` adds `ai_providers`, `ai_chat` and `ai_chat_main`. The forms "
            "save through the same `POST /api/admin/server-config` and key routes as before. Off: the AI and Server "
            "areas as before and the three fields are null. Read on every request."
        ),
    ),
    Switch(
        name="claude_enterprise_analytics",
        purpose="rollout",
        issue=7288,
        introduced="2026-11-12",
        config_keys=("features", "claude_enterprise_analytics"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Claude Enterprise usage in Agnes: the scheduled sync of tables registered with source type "
            "`claude_enterprise` pulls per-user token usage and engagement from the Claude Enterprise Analytics "
            "API, using the key stored on a `claude_enterprise` source connection. Off: such tables are skipped "
            "by every sync pass and keep whatever they already hold, a `claude_enterprise` connection cannot be "
            "created and its tables cannot be registered, the connection key test says the feature is off, and "
            "Add source does not offer it. Read on every request."
        ),
    ),
    Switch(
        name="artifact_reader_version",
        purpose="rollout",
        issue=7359,
        introduced="2026-11-12",
        config_keys=("features", "artifact_reader_version"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Per-reader live data keeps readers on the version they can use: while the current version of an "
            "artifact in `viewer` data mode waits for its security check, is flagged, needs an admin or failed, "
            "Readers, Commenters and public-link visitors see the newest version whose check approved it, with "
            "its live data, and every live-data call runs that version's queries. Editors still see the current "
            "version, and the detail page, the status bar, the hold notification, the CLI and MCP say which "
            "version readers see. Off: every reader sees the current version and its data is held until its "
            "check passes. Read on every request."
        ),
    ),
    Switch(
        name="jobs_retention",
        purpose="rollout",
        issue=7406,
        introduced="2026-11-13",
        config_keys=("features", "jobs_retention"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Background job retention: the hourly `jobs-prune` job deletes finished jobs (done or failed) older "
            "than `retention.jobs_days` (default 30, 0 keeps them forever), in batches of 5,000 for about 20 "
            "seconds a run. Queued and running jobs stay, and so do agent runs and the SharePoint permission "
            "refresh and folder reindex jobs, whose finished rows other code reads later. Off: finished jobs "
            "are kept forever, as before. Read on every run."
        ),
    ),
    Switch(
        name="telemetry_identity_hints",
        purpose="rollout",
        issue=7623,
        introduced="2026-11-16",
        config_keys=("features", "telemetry_identity_hints"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Identity hints: a client identity seen through a shared telemetry token keeps the latest "
            "`user.email` and `agnes.user` its sessions sent when neither matched an active account, and "
            "`agnes admin telemetry identities`, its API and MCP tool show them as a hint for `assign`; the hint "
            "never attributes a session. `agnes admin telemetry claims <identity-id>` reads the identity's "
            "latest stored telemetry batches. Off: no hint is stored or shown, and "
            "`GET /api/admin/telemetry/identities/{identity_id}/claims` answers 404. Postgres only. Read on "
            "every request."
        ),
    ),
    Switch(
        name="telemetry_identity_paging",
        purpose="rollout",
        issue=7746,
        introduced="2026-11-18",
        config_keys=("features", "telemetry_identity_paging"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Identity paging: `agnes admin telemetry identities`, its API and MCP tool show how many of each "
            "client identity's sessions are unassigned, list only the identities with unassigned sessions, most "
            "first (`--with-unassigned-sessions`), and page past one page with a total (`--cursor`, `--all`). "
            "Off: the list is one page of the most recently seen identities, as before. Postgres only. Read on "
            "every request."
        ),
    ),
    Switch(
        name="telemetry_identity_assign",
        purpose="rollout",
        issue=7747,
        introduced="2026-11-18",
        config_keys=("features", "telemetry_identity_assign"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Assign from Telemetry health: each identity under Sessions without an account gets an Assign "
            "action and, from its identity hint, a suggested account (an exact e-mail match, a contractor "
            "`c_<user>@<domain>` address, or a personal address whose name matches exactly one account, the "
            "last at lower confidence); a suggestion is never applied on its own. While telemetry_health is "
            "also on, the hourly `telemetry-identity-watch` job sends admins one Inbox notification when "
            "identities newly need an account (a first hint, or several owner-less sessions in a day), once "
            "per identity. Off: the page "
            "lists the identities without actions or suggestions and no notification is sent. Postgres only. "
            "Read on every request and run."
        ),
    ),
    Switch(
        name="vertex_request_labels",
        purpose="rollout",
        issue=7621,
        introduced="2026-11-17",
        config_keys=("features", "vertex_request_labels"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="operations",
        editable=True,
        description=(
            "Vertex billing labels: every Claude call to Vertex AI, from the chat broker and from server-side "
            "clients, carries the X-Vertex-AI-Labels header with agnes_instance (instance.slug, else "
            "product_events.instance_slug, else the host of server.public_url), agnes_workload when the call has a "
            "workload, agnes_hostname (the host of server.public_url), gcp_project_id and gcp_project_number (read "
            "once from the GCE metadata server; left out where there is none), and the static labels in "
            "ai.vertex.request_labels, plus one x-goog-agent-platform-observability-label-<key> header "
            "per label for Vertex's inference request log; Gemini calls through the Vertex SDK carry the labels in the "
            "request body, so the Cloud Billing export splits one Vertex project's spend per instance. Chat "
            "models on Vertex's OpenAI-compatible endpoint stay unlabelled. A label that breaks Vertex's rules is "
            "cleaned or dropped, never sent. Off: no label is added. The broker drops a sandbox's own "
            "X-Vertex-AI-Labels header either way. Read on every call."
        ),
    ),
    Switch(
        name="memory_check_backfill",
        purpose="rollout",
        issue=7705,
        introduced="2026-11-17",
        config_keys=("features", "memory_check_backfill"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Memory items applied without a memory check get one, so the scheduled re-check covers them too. "
            "When a re-check tick has fewer than three items due and today's check budget has room, it drafts "
            "checks for one active, shared item that has none, the one changed longest ago, and asks for that "
            "item to be re-checked; the next tick runs the check like any other re-check, and a check that "
            "fails files the usual update proposal for a person. An item the check runner cannot read as its "
            "audience is skipped until it can; an item whose drafting returned no check is not tried again until "
            "it is revised. Drafting counts toward check_daily_budget_usd. Off: as before, an item without a "
            "check is never re-checked. Postgres only. Read on every re-check tick."
        ),
    ),
    Switch(
        name="okta_groups_upfront",
        purpose="rollout",
        issue=7804,
        introduced="2026-11-19",
        config_keys=("features", "okta_groups_upfront"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The Okta group source in group mode creates every group its prefix finds as soon as it lists them, "
            "with no members yet, so access can be granted to a group before any of its members has signed in. "
            "Members join it on their next group sync as before. It runs once per group listing, at most every "
            "15 minutes per process, during the group sync of any signed-in person; it deletes nothing and leaves "
            "existing groups as they are. Off: a group appears only when the first of its members is synced. "
            "Read on every group listing."
        ),
    ),
)

_BY_NAME: dict[str, Switch] = {s.name: s for s in SWITCHES}


def get_switch(name: str) -> Switch:
    """The registry entry, or `KeyError` if there is none.

    Deliberately strict: a typo'd switch name is a programming error, and a
    silent `None` would resolve as "off" at the callsite.
    """
    return _BY_NAME[name]


def switch_value(name: str) -> Any:
    """Resolve a switch to its effective value.

    Order, identical for every switch and unchanged from the convention
    `feature_enabled` established:

        env var  >  server-config overlay  >  instance.yaml base  >  default

    The middle two collapse into one step: `config/loader.py` deep-merges the
    writable admin overlay over the static base at load time, so `get_value`
    already returns the fully-resolved value.

    `on_invalid` decides what an unrecognized `select` token does — fall back
    to the default (the common case) or raise (`analytics.backend`, where a
    typo must fail loudly at boot rather than silently pick a backend).

    Raises `ValueError` for a switch that declares `runtime_view`: its
    running value does not come from the merged config this function reads,
    so answering from here would be silently wrong rather than merely
    unavailable. See `Switch.runtime_view`.
    """
    switch = get_switch(name)

    if switch.runtime_view:
        raise ValueError(
            f"switch_value({name!r}): this switch's runtime does not read the merged "
            "config switch_value() resolves from — it reads the writable server-config "
            "overlay file ALONE, via app.chat.config.load_chat_config. Calling "
            "switch_value() here would silently return the wrong value for an instance "
            "that only set it in the static instance.yaml base. Read it through "
            "app/api/admin.py::_chat_flag_runtime_view (or the switch's own runtime "
            "read site) instead."
        )

    # Local import: `app.instance_config` imports this module, so a
    # module-level import here would be circular. Precedent:
    # `src/analytics_backend.py::resolve_analytics_backend_name`.
    import os

    from app.instance_config import (
        LEGACY_ENV_VARS,
        _warn_legacy_once,
        coerce_flag_value,
        get_value_with_legacy,
    )

    raw: Any = None
    if switch.env_var:
        raw = os.environ.get(switch.env_var)
        if raw is None and switch.env_var in LEGACY_ENV_VARS:
            # Retired spelling — see app.instance_config.LEGACY_ENV_VARS. The
            # YAML fallback below warns via `get_value_with_legacy`; this
            # branch has to warn for itself, or an operator who exported ONLY
            # the retired variable is never told to rename it before the
            # compatibility window closes.
            legacy_env = LEGACY_ENV_VARS[switch.env_var]
            raw = os.environ.get(legacy_env)
            if raw is not None:
                _warn_legacy_once(legacy_env, switch.env_var)
    if raw is None and switch.config_keys:
        raw = get_value_with_legacy(*switch.config_keys, default=None)
    if raw is None:
        return switch.default

    if switch.kind == "bool":
        return coerce_flag_value(raw, switch.default)

    if switch.kind == "int":
        try:
            return int(raw)
        except (TypeError, ValueError):
            return switch.default

    if switch.kind == "select" and isinstance(raw, bool):
        raw = "on" if raw else "off"
    value = str(raw).strip().lower()
    if switch.kind == "select" and value not in switch.options:
        if switch.on_invalid == "raise":
            raise ValueError(
                f"invalid value {value!r} for switch {switch.name!r}; expected one of {', '.join(switch.options)}"
            )
        return switch.default
    return value
