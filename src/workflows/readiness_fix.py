from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from src.workflows import definition_view as view
from src.workflows import rights
from src.workflows.validator import iter_steps


@dataclass(frozen=True)
class Fix:
    text: str
    actor: str
    link: str | None = None
    admin_link: bool = False
    ask_text: str | None = None
    steps: tuple[tuple[str, str], ...] = ()
    owner_only: bool = False
    others_text: str | None = None
    admin_text: str | None = None
    admin_extra_link: str | None = None
    designer: bool = False
    manage_ask_text: str | None = None
    admin_manage_ask_text: str | None = None
    settings_only: bool = False
    super_ask_text: str | None = None

    def project(
        self, *, admin: bool, owner: bool = False, manage: bool = True, settings: bool = True
    ) -> dict[str, Any]:
        steps = [{"id": step_id, "label": label} for step_id, label in self.steps]
        shown = self._shown(admin=admin, owner=owner, manage=manage, settings=settings)
        return {"fix_in_definition": False, **shown, "steps": steps}

    def _shown(self, *, admin: bool, owner: bool, manage: bool, settings: bool) -> dict[str, Any]:
        if admin and settings and self.admin_text is not None:
            blocked = self.designer and not manage and self.admin_manage_ask_text is not None
            return {
                "fix_text": self.admin_manage_ask_text if blocked else self.admin_text,
                "fix_link": self.admin_extra_link or (None if blocked else self.link),
                "fix_actor": self.actor,
                "fix_in_definition": self.designer and not blocked,
            }
        if self.owner_only and not owner:
            return {"fix_text": self.others_text, "fix_link": None, "fix_actor": self.actor}
        if self.settings_only and not settings:
            return {
                "fix_text": self.super_ask_text or self.ask_text or self.text,
                "fix_link": None,
                "fix_actor": self.actor,
            }
        if self.designer and not manage:
            return {
                "fix_text": self.manage_ask_text or self.text,
                "fix_link": None,
                "fix_actor": self.actor,
            }
        show_link = self.link is not None and (admin or not self.admin_link)
        text = self.text if admin or self.ask_text is None else self.ask_text
        return {
            "fix_text": text,
            "fix_link": self.link if show_link else None,
            "fix_actor": self.actor,
            "fix_in_definition": self.designer,
        }


def public_origin() -> str:
    from urllib.parse import urlsplit

    from app.instance_config import get_public_url

    try:
        raw = get_public_url().strip()
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return ""
    try:
        port = parts.port
    except ValueError:
        return ""
    if port is not None and not 1 <= port <= 65535:
        return ""
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        return ""
    return raw.rstrip("/")


def absolute_url(link: str | None) -> str:
    if not link or not link.startswith("/") or link.startswith("//"):
        return ""
    origin = public_origin()
    return f"{origin}{link}" if origin else ""


EMPTY_PROJECTION: dict[str, Any] = {
    "fix_text": None,
    "fix_link": None,
    "fix_actor": None,
    "fix_in_definition": False,
    "steps": [],
}


def source_link(source_id: str) -> str:
    return f"/admin/mcp-sources/{quote(source_id, safe='')}"


def tool_grants_link(tool_id: str) -> str:
    return f"/admin/mcp-tools/{quote(tool_id, safe='')}/grants"


def own_connection_link(source_id: str) -> str:
    return f"/connections/{quote(source_id, safe='')}"


def step_label(name: str) -> str:
    words = re.sub(r"[-_]+", " ", name).strip()
    return words[:1].upper() + words[1:]


def _steps_matching(definition: dict[str, Any], wanted: Callable[[str], bool]) -> tuple[tuple[str, str], ...]:
    seen: dict[str, str] = {}
    for name, body in iter_steps(list(definition.get("do") or [])):
        if isinstance(body, dict) and any(wanted(c) for c in view.step_contracts(definition, name)):
            seen.setdefault(name, step_label(name))
    return tuple(seen.items())


def steps_calling(definition: dict[str, Any], operation: str) -> tuple[tuple[str, str], ...]:
    return _steps_matching(definition, lambda contract: contract == operation)


def steps_for_provider(
    definition: dict[str, Any], provider: str, covers: Callable[[str], bool] | None = None
) -> tuple[tuple[str, str], ...]:
    from src.workflows import contracts as contract_registry

    def wanted(name: str) -> bool:
        contract = contract_registry.get_contract(name)
        if contract is None or contract.provider.lower() != provider.lower():
            return False
        return covers is None or covers(name)

    return _steps_matching(definition, wanted)


def ask_admin(action: str) -> str:
    return f"Ask an admin to {action}"


def ask_super_admin(action: str) -> str:
    return f"Ask a super admin to {action}"


def ask_owner_to_change(what: str) -> str:
    return f"Ask the workflow's owner to change it in the workflow designer: {what}"


def admin_fix(
    action: str,
    link: str | None,
    steps: tuple[tuple[str, str], ...] = (),
    actor: str = "admin",
    settings_only: bool | None = None,
) -> Fix:
    return Fix(
        text=action[:1].upper() + action[1:],
        actor=actor,
        link=link,
        admin_link=True,
        ask_text=ask_admin(action),
        steps=steps,
        settings_only=link == SERVER_CONFIG if settings_only is None else settings_only,
        super_ask_text=ask_super_admin(action),
    )


def designer_fix(what: str, extra: str | None = None, extra_link: str | None = None, workflow_id: str = "") -> Fix:
    text = f"{DESIGNER_PREFIX}{what}"
    ask = ask_owner_to_change(what)
    return Fix(
        text=text,
        actor="owner",
        link=designer_link(workflow_id) if workflow_id else None,
        designer=True,
        manage_ask_text=ask,
        admin_text=f"{text}, or {extra}" if extra else None,
        admin_manage_ask_text=f"{ask}, or {extra}" if extra else None,
        admin_extra_link=extra_link if extra else None,
    )


def mutating_fix(
    gap: rights.MutatingGap,
    source: dict[str, Any],
    whose: str,
    steps: tuple[tuple[str, str], ...],
) -> Fix:
    name = source.get("name") or source["id"]
    tool = gap.tool_name or "the tool"
    if gap.reason == "not_registered":
        return admin_fix(
            f"register {tool} as an enabled passthrough tool on connection {name}", source_link(source["id"]), steps
        )
    if gap.reason == "disabled":
        return admin_fix(f"enable {tool} on connection {name}", source_link(source["id"]), steps)
    if gap.reason == "not_passthrough":
        return admin_fix(f"set {tool} on connection {name} to passthrough mode", source_link(source["id"]), steps)
    if gap.reason == "duplicate":
        return admin_fix(
            f"remove the duplicate registrations of {tool} on connection {name}", source_link(source["id"]), steps
        )
    if gap.reason == "no_mutating_grant" and gap.tool_id:
        return admin_fix(
            f"give a group that {whose} belongs to a mutating grant on {tool}", tool_grants_link(gap.tool_id), steps
        )
    return Fix(text="Change the workflow so the step names a passthrough tool", actor="none", steps=steps)


DESIGNER = "/workflows/{wf}?designer=1"
DESIGNER_PREFIX = "Change it in the workflow designer: "
WORKFLOW_PAGE = "/workflows/{wf}"
WORKFLOW_SETTINGS = "/workflows/{wf}?tab=settings"
LENDER_PAGE = "/workflow-consents/{wf}"
SERVER_CONFIG = "/admin/server-config"
CONNECTIONS_ADMIN = "/admin/mcp-sources"
RETRY = "Use Check connections to retry; if it repeats, look at the connection"
REPORT = "Try again; if it repeats, report it"


@dataclass(frozen=True)
class Rule:
    text: str
    actor: str
    link: str | None = None
    person_text: str | None = None
    person_link: str | None = None
    settings: bool = False


def _designer(what: str, person_text: str | None = None, person_link: str | None = None) -> Rule:
    return Rule(f"{DESIGNER_PREFIX}{what}", "owner", DESIGNER, person_text, person_link)


def _admin(action: str, link: str | None = SERVER_CONFIG, settings: bool | None = None) -> Rule:
    return Rule(action, "admin", link, settings=link == SERVER_CONFIG if settings is None else settings)


def _operator(action: str) -> Rule:
    return Rule(action, "operator")


_ASKED_BY_OWNER = (
    "The workflow's owner asks them with Ask lenders on the Versions tab or agnes workflow consent ask, and Agnes "
    "sends them one notification that opens {page}, where they lend it without needing access to the workflow"
)
_LENDER_CONSENT = (
    "{who} has to lend the connection for everything this workflow asks for. "
    + _ASKED_BY_OWNER
    + "; a narrower consent they already gave is withdrawn there first and then lent again"
)
_ASK_TO_LEND = (
    "Someone has to lend the connection for everything this workflow asks for. "
    + _ASKED_BY_OWNER
    + "; a narrower consent is withdrawn there first"
)
_LENDER_AGENT = (
    "{who} has to lend their agent to this workflow. "
    + _ASKED_BY_OWNER
    + ", or they use the command agnes workflow consent grant, the agent as the connection (agent:<agent>) and one "
    "--operation run:<step> or approve:<step> per step named above"
)
_ASK_AGENT = (
    "The agent's owner has to lend it to this workflow. "
    + _ASKED_BY_OWNER
    + ", or they use the command agnes workflow consent grant, the agent as the connection (agent:<agent>) and one "
    "--operation run:<step> or approve:<step> per step named above"
)
_SENDER_CONSENT = (
    "{who} has to approve sending email as them with the command agnes workflow consent grant --connection "
    "agnes-mail --operation email.send, giving the recipients, digest, fingerprint and version this check lists. "
    "Agnes does not ask them"
)
_ASK_SENDER = (
    "The sender has to approve sending email as them with the command agnes workflow consent grant --connection "
    "agnes-mail --operation email.send, giving the recipients, digest, fingerprint and version this check lists. "
    "Agnes does not ask them"
)
_OWNER_RELAYED = (_LENDER_CONSENT, _LENDER_AGENT, _SENDER_CONSENT)

DEFAULT_REMEDIES: dict[str, Rule] = {
    "not_a_workflow": Rule(REPORT, "none"),
    "version_missing": Rule(REPORT, "none"),
    "readiness_failed": Rule(REPORT, "none"),
    "workflow_paused": Rule("Resume it", "owner", WORKFLOW_PAGE),
    "owner_inactive": _admin("reactivate the owner's account or hand the workflow to someone else", "/admin/users"),
    "no_steps": _designer("add the first step"),
    "budget_cap_missing": _designer("set the workflow's dollar budget"),
    "form_schema": _designer("correct the form definition"),
    "form_submitter": _designer("name a submitter who is an active person"),
    "form_submitter_approves": _designer("separate the form's submitter from its approval"),
    "definition_changed": _designer("save the definition again as a new version"),
    "definition_invalid": _designer("fix the problem named above"),
    "contract_drift": _designer("review the step against the action's current contract and save a new version"),
    "budget_redo_unfundable": _designer("lower the budget of the step that is rewritten or raise the workflow budget"),
    "step_budget_exceeds_run": _designer("lower the step budgets or raise the workflow budget"),
    "data_sql_invalid": _designer("correct the SQL"),
    "tool_unavailable": _designer("name a tool the connection offers, or ask an admin to enable it"),
    "tool_not_readable": _designer("use tool.write with an approval, or ask an admin to mark the tool read-only"),
    "agent_tool_not_allowed": _designer(
        "bind an agent whose action policy lists the tool, or add the tool to the agent's action policy"
    ),
    "recipients_over_ceiling": _designer("lower the step's max to the instance limit"),
    "data_table_access": _designer("query only tables the owner may read"),
    "data_tables_unresolved": _designer("name tables that exist"),
    "data_table_missing": _designer("pick the agent's tables from the catalog"),
    "binding_collection": _designer("point the binding at a collection the owner may read"),
    "collection_files_are_tables": _designer("list the collection's tables under the agent step's data.tables"),
    "binding_person": _designer("point the binding at an active person"),
    "role_unresolved": _designer("point the binding at a role address that one active person holds"),
    "escalation_unresolved": _designer("escalate the question to an active person other than the one asked first"),
    "binding_artifact": _designer("point the binding at an artifact the owner can change"),
    "binding_connection": _designer("point the binding at a connection the owner may use"),
    "binding_web_domain": _designer("use a public web domain"),
    "web_domains_missing": _designer("name the domains the workflow may read"),
    "template_unmapped": Rule(
        "Change it in the workflow designer: pick an available sandbox template or remove it", "owner", DESIGNER
    ),
    "approver_unusable": _designer("choose an approver agent that is ready"),
    "disclosure_blocked": _designer("remove the pairing that is not supported"),
    "agent_owner": _designer("use an agent the owner owns or one lent to the workflow"),
    "agent_not_lendable": _designer(
        "choose an agent that can be lent", "{who} has to change the agent so it can be lent"
    ),
    "agent_missing": _designer("use an agent that exists", "{who} has to create or restore the agent"),
    "agent_not_ready": _designer("use an agent that is ready", "{who} has to finish the agent"),
    "agent_paused": _designer("use an agent that is not paused", "{who} has to unpause the agent"),
    "artifact_missing": _designer("use an artifact that exists"),
    "artifact_not_allowed": _designer("use an artifact the owner can change"),
    "agent_lender_unknown": _designer("choose an active person as the lender"),
    "agent_loan_missing": Rule(
        _ASK_AGENT,
        "owner",
        WORKFLOW_SETTINGS,
        _LENDER_AGENT,
        WORKFLOW_SETTINGS,
    ),
    "consent_person_unknown": _designer("name a person who has an account"),
    "consent_person_inactive": _designer("name an active person"),
    "consent_missing": Rule(
        _ASK_TO_LEND,
        "owner",
        WORKFLOW_SETTINGS,
        _LENDER_CONSENT,
        WORKFLOW_SETTINGS,
    ),
    "consent_resources": Rule(
        _ASK_TO_LEND,
        "owner",
        WORKFLOW_SETTINGS,
        _LENDER_CONSENT,
        WORKFLOW_SETTINGS,
    ),
    "consent_outputs": Rule(
        _ASK_TO_LEND,
        "owner",
        WORKFLOW_SETTINGS,
        _LENDER_CONSENT,
        WORKFLOW_SETTINGS,
    ),
    "consent_operation_uncovered": Rule(
        "Ask a lender to cover this operation in their consent, or change the step", "owner", WORKFLOW_SETTINGS
    ),
    "sender_unknown": _designer("name a sender who has an account"),
    "sender_inactive": _designer("name an active sender"),
    "sender_consent_missing": Rule(
        _ASK_SENDER,
        "owner",
        WORKFLOW_SETTINGS,
        _SENDER_CONSENT,
        WORKFLOW_SETTINGS,
    ),
    "phone_agent_unknown": _designer("choose an agent that exists"),
    "phone_agent_unavailable": _designer("choose an agent that is ready"),
    "phone_agent_not_allowed": _designer("choose an agent that may place calls"),
    "jira_project_invalid": _designer("write the project as <site id>/<KEY>/<issue type>"),
    "jira_required_fields": _designer("pick an issue type that needs only a summary and a description"),
    "jira_description_required": _designer("give the step a non-blank description"),
    "jira_issue_type_unchecked": Rule(RETRY, "owner"),
    "nested_missing": _designer("name a workflow that exists"),
    "nested_other_owner": _designer("nest only your own workflows"),
    "nested_cycle": _designer("remove the cycle or flatten the nesting"),
    "connection_not_pinned": Rule("Activate this version again to pin the connection", "owner"),
    "connection_pin_gone": Rule("Set up a connection, then activate this version again", "owner"),
    "nested_not_active": Rule("Activate the nested workflow at the pinned version first", "owner"),
    "nested_not_ready": Rule("Fix the nested workflow named above first", "owner"),
    "probe_limit": _designer("split the workflow so it uses fewer connections"),
    "connection_unreachable": Rule(RETRY, "owner"),
    "connection_unknown": Rule(RETRY, "owner"),
    "connection_not_configured": _admin("set up the connection", "/admin/mcp-sources/new"),
    "connection_disabled": _admin("turn the connection on", CONNECTIONS_ADMIN),
    "connection_not_granted": _admin("give this person's group access to the connection", CONNECTIONS_ADMIN),
    "connection_not_connected": Rule("Connect your own account to the connection", "owner"),
    "voice_switched_off": _admin("turn on voice"),
    "mail_not_configured": _operator(
        "The operator of this deployment has to set SMTP_HOST and the related SMTP settings (SMTP_PORT, SMTP_USER, "
        "SMTP_PASSWORD) in the server environment"
    ),
    "mail_insecure": _operator(
        "The operator of this deployment has to set SMTP_USE_TLS=true in the server environment"
    ),
    "voice_twilio_missing": _admin("set the Twilio credentials"),
    "voice_gemini_missing": _admin("set the Gemini credentials for voice"),
    "phone_extraction_llm_missing": _admin("configure an extraction model"),
    "phone_public_url_missing": _admin("set the public URL of this instance"),
    "phone_public_url_not_https": _admin("make the public URL of this instance https"),
    "phone_caller_id_missing": _admin("set a number to ring from for this agent"),
    "phone_daily_cap_zero": _admin("raise the daily call cap above zero"),
    "step_network_unavailable": _operator(
        "The operator of this deployment has to run the apps-runner sidecar from the same release as Agnes and make it "
        "reachable at APPS_RUNNER_URL; it creates each workflow step's own network"
    ),
    "provider_cannot_confine": _operator(
        "The operator of this deployment has to run chat sandboxes on the docker provider (chat.provider in the "
        "instance configuration file, or AGNES_CHAT_PROVIDER in the server environment)"
    ),
    "job_not_granted": _admin(
        "grant the workflow the job this version starts on its Settings tab, under Job grant (agnes workflow "
        "grant-job); when another version is active, grant it together with activating this version, so the active "
        "one keeps its job until then",
        None,
        False,
    ),
    "job_not_found": _admin("deploy the app with the granted job, or grant a job the app declares", None, False),
    "app_not_runnable": _admin("start or deploy the app on its page in Admin, Apps", "/admin/apps", False),
    "job_params_invalid": _designer(
        "set the params the job needs in the step's panel, or under input.params in the definition, and save a new "
        "version"
    ),
    "job_has_schedule": _admin(
        "set the job's schedule to manual in the app's agnes-config/jobs.json and deploy the app", None, False
    ),
    "service_account_changed": _admin(
        "bind the app to its service account again, or grant the job again on the workflow's Settings tab, under "
        "Job grant (agnes workflow grant-job)",
        None,
        False,
    ),
    "service_account_inactive": _admin("reactivate the app's service account", "/admin/users", False),
    "sandbox_config_unreadable": _admin("repair the sandbox configuration"),
    "replies_template_invalid": _admin("correct the reply address template"),
    "replies_authserv_missing": _admin("set the trusted authentication server id for replies"),
    "replies_mailbox_missing": _admin(
        "set the reply mailbox credentials with the command agnes workflow reply-mailbox set", None, True
    ),
    "replies_mailbox_unreachable": _admin("check the reply mailbox credentials and server", None, True),
}


def _lender_page(encoded_id: str) -> str:
    path = LENDER_PAGE.format(wf=encoded_id)
    return absolute_url(path) or path


def _fill(text: str, encoded_id: str, **values: str) -> str:
    from string import Formatter

    slots = {name for _literal, name, _spec, _conversion in Formatter().parse(text) if name}
    if "page" in slots:
        values["page"] = _lender_page(encoded_id)
    return text.format(**values) if slots else text


def designer_link(workflow_id: str) -> str:
    return DESIGNER.format(wf=quote(workflow_id, safe=""))


def default_fix(
    code: str,
    workflow_id: str,
    person: str | None = None,
) -> Fix | None:
    rule = DEFAULT_REMEDIES.get(code)
    if rule is None:
        return None
    encoded = quote(workflow_id, safe="")
    link = rule.link.format(wf=encoded) if rule.link else None
    if person and rule.person_text:
        text = _fill(rule.person_text, encoded, who=person)
        if rule.person_text in _OWNER_RELAYED:
            return Fix(text=text, actor="owner", link=link, owner_only=True, others_text=text)
        return Fix(text=text, actor=f"person:{person}")
    designer_what = rule.text.removeprefix(DESIGNER_PREFIX) if rule.link == DESIGNER else None
    if rule.actor == "admin":
        return admin_fix(rule.text, link, settings_only=rule.settings)
    if rule.link == WORKFLOW_SETTINGS:
        text = _fill(rule.text, encoded)
        return Fix(text=text, actor=rule.actor, link=link, owner_only=True, others_text=text)
    if designer_what is not None:
        return Fix(
            text=rule.text,
            actor=rule.actor,
            link=link,
            designer=True,
            manage_ask_text=ask_owner_to_change(designer_what),
        )
    return Fix(text=rule.text, actor=rule.actor, link=link)
