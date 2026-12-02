from __future__ import annotations

import json
import re
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, api_patch, api_post, error_detail, error_detail_object
from cli.commands.admin_artifacts import resolve_user_id
from cli.lib.terminal_text import terminal_plain
from cli.lib.user_input import read_user_text_or_stdin

brain_score_app = typer.Typer(
    help=(
        "Write Brain Score question sets and the expected answers people should get.\n\n"
        "Sets, questions and personas live only on the server, so there is no --scope; "
        "text output ends with source: server and --json labels origin: server."
    ),
    no_args_is_help=True,
)
sets_app = typer.Typer(help="Create and manage Brain Score sets.", no_args_is_help=True)
questions_app = typer.Typer(help="Add and change the questions of a set.", no_args_is_help=True)
personas_app = typer.Typer(help="Choose the people a set is answered as.", no_args_is_help=True)
brain_score_app.add_typer(sets_app, name="sets")
brain_score_app.add_typer(questions_app, name="questions")
brain_score_app.add_typer(personas_app, name="personas")

_BASE = "/api/admin/brain-score"
_INVISIBLE = re.compile("[\\u200b-\\u200f\\u2028-\\u202e\\u2066-\\u2069]")
_CANDIDATES_SHOWN = 10
_DISABLED = "brain_score_disabled"
_SAVE_TIMEOUT_S = 240.0


def _plain(value: object) -> str:
    return " ".join(terminal_plain(_INVISIBLE.sub(" ", str(value if value is not None else ""))).split())


def _block(value: object) -> str:
    return "\n".join(_plain(line) for line in str(value or "").splitlines())


def _stop(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


def _fail(resp) -> typer.Exit:
    typer.echo(f"Failed: {_block(error_detail(resp))}", err=True)
    detail = error_detail_object(resp)
    if resp.status_code == 404 and isinstance(detail, dict) and detail.get("error") == _DISABLED:
        typer.echo("Brain Score is switched off on this server.", err=True)
    return typer.Exit(1)


def _ok(resp, *codes: int) -> Any:
    if resp.status_code not in (codes or (200,)):
        raise _fail(resp)
    return resp.json() if resp.content else None


def _emit(body: Any, as_json: bool) -> bool:
    if as_json:
        shaped = {**body, "origin": "server"} if isinstance(body, dict) else {"data": body, "origin": "server"}
        typer.echo(json.dumps(shaped, indent=2, default=str))
    return as_json


def _candidates(rows: list[dict]) -> str:
    shown = rows[:_CANDIDATES_SHOWN]
    lines = [f"  {_plain(r['id'])}  {_plain(r['title'])}" for r in shown]
    if len(rows) > len(shown):
        lines.append(f"  and {len(rows) - len(shown)} more")
    return "\n".join(lines)


def _resolve_set(ref: str, archived: bool = False) -> str:
    wanted = ref.strip()
    rows = _ok(api_get(f"{_BASE}/sets", params={"archived": "true" if archived else "false"}))["data"]
    by_id = [r for r in rows if r["id"] == wanted]
    if by_id:
        return by_id[0]["id"]
    by_title = [r for r in rows if r["title"].casefold() == wanted.casefold()]
    if len(by_title) == 1:
        return by_title[0]["id"]
    kind = "archived sets" if archived else "sets"
    if by_title:
        raise _stop(f"More than one set is titled {_plain(wanted)!r}; use the id:\n{_candidates(by_title)}")
    if not rows:
        raise _stop(f"No {kind} found. Create one with: agnes brain-score sets create TITLE")
    raise _stop(f"No set matches {_plain(wanted)!r}. Your {kind}:\n{_candidates(rows)}")


def _persona_name(persona: dict) -> str:
    return _plain(persona.get("label") or persona["user_id"])


def _match_persona(ref: str, personas: list[dict]) -> str:
    wanted = ref.strip()
    found = [p for p in personas if p["id"] == wanted]
    if not found:
        found = [p for p in personas if (p.get("label") or "").casefold() == wanted.casefold()]
    if len(found) == 1:
        return found[0]["id"]
    lines = "\n".join(f"  {_plain(p['id'])}  {_persona_name(p)}" for p in personas) or "  none"
    if found:
        raise _stop(f"More than one persona is called {_plain(wanted)!r}; use the id:\n{lines}")
    raise _stop(f"No persona of this set matches {_plain(wanted)!r}. Personas:\n{lines}")


def _set_detail(set_id: str) -> dict:
    return _ok(api_get(f"{_BASE}/sets/{encode_segment(set_id)}"))


def _set_line(row: dict) -> str:
    parts = [_plain(row["id"]), _plain(row["title"])]
    if row.get("pinned"):
        parts.append("pinned")
    if row.get("archived_at"):
        parts.append("archived")
    return "  ".join(parts)


def _answer_text(value: str) -> str:
    if value == "-":
        return read_user_text_or_stdin("-").rstrip("\r\n")
    return value


def _per_person(entries: list[str], personas: list[dict]) -> dict[str, str]:
    given: dict[str, str] = {}
    for entry in entries:
        name, sep, text = entry.partition("=")
        if not sep or not name.strip():
            raise typer.BadParameter(f"{entry!r} is not PERSONA=TEXT", param_hint="--per-person")
        given[_match_persona(name, personas)] = _answer_text(text) if text == "-" else text
    return given


def _should_use(name: str) -> dict:
    found = _ok(api_get(f"{_BASE}/definitions", params={"q": name.strip(), "exact": "true"}))["data"]
    exact = [d for d in found if d["name"].casefold() == name.strip().casefold()]
    if len(exact) == 1:
        return {"kind": exact[0]["kind"], "id": exact[0]["id"]}
    if exact:
        lines = "\n".join(f"  {_plain(d['name'])} ({_plain(d['kind'])}, {_plain(d['id'])})" for d in exact)
        raise _stop(f"More than one definition is named {_plain(name)!r}:\n{lines}")
    raise _stop(f"No certified query or metric you can read is named {_plain(name)!r}.")


def _hidden_notice(names: list[str]) -> None:
    for name in dict.fromkeys(names):
        typer.echo(f"Answers for {name} are hidden: you may not view as this person.", err=True)


def _question_lines(question: dict, names: dict[str, str]) -> list[str]:
    head = f"{_plain(question['id'])}  {_plain(question['question'])}"
    extras = []
    if question.get("repeats", 1) != 1:
        extras.append(f"asked {question['repeats']} times")
    path = question.get("trusted_path")
    if path:
        extras.append(f"should use {_plain(path['name'])}")
    lines = [head + (f"  ({', '.join(extras)})" if extras else "")]
    for item in question.get("expectations", []):
        who = names.get(item["persona_id"], _plain(item["persona_id"]))
        if item.get("content_hidden"):
            lines.append(f"    {who}: hidden")
        else:
            lines.append(f"    {who}: {_block(item.get('expected_text'))}")
    return lines


def _hidden_names(detail: dict, names: dict[str, str]) -> list[str]:
    hidden = [names[p["id"]] for p in detail["personas"] if not p.get("may_view", True)]
    for question in detail["questions"]:
        hidden += [
            names.get(e["persona_id"], e["persona_id"]) for e in question["expectations"] if e.get("content_hidden")
        ]
    return hidden


def _checks_report(question: dict, personas: list[dict], echo_summaries: bool) -> None:
    names = {p["id"]: _persona_name(p) for p in personas}
    hidden = []
    for item in question.get("expectations", []):
        who = names.get(item["persona_id"], _plain(item["persona_id"]))
        if item.get("content_hidden"):
            hidden.append(who)
        elif echo_summaries:
            typer.echo(f"{who}: {_block(item.get('checks_summary'))}")
    _hidden_notice(hidden)


@sets_app.command("list")
def list_sets(
    archived: bool = typer.Option(False, "--archived", help="Show archived sets instead"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List Brain Score sets.

    Sets live only on the server, so there is no --scope; the output says source: server.
    """
    body = _ok(api_get(f"{_BASE}/sets", params={"archived": "true" if archived else "false"}))
    if _emit(body, as_json):
        return
    rows = body["data"]
    if not rows:
        typer.echo("No archived sets." if archived else "No sets yet.")
    for row in rows:
        score = "no score yet" if row.get("score") is None else f"score {row['score']}"
        counts = f"{row['question_count']} questions, {row['persona_count']} people"
        typer.echo(f"{_set_line(row)}  {counts}  {score}")
    typer.echo("source: server")


@sets_app.command("show")
def show_set(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show a set with its questions, expected answers and people.

    Sets live only on the server, so there is no --scope; the output says source: server.
    Expected answers of people you may not view as are left out and named on stderr.
    """
    detail = _set_detail(_resolve_set(set_ref))
    names = {p["id"]: _persona_name(p) for p in detail["personas"]}
    hidden = _hidden_names(detail, names)
    if _emit(detail, as_json):
        _hidden_notice(hidden)
        return
    typer.echo(_set_line(detail["set"]))
    typer.echo(f"Questions ({len(detail['questions'])}):")
    for question in detail["questions"]:
        for line in _question_lines(question, names):
            typer.echo(f"  {line}")
    typer.echo(f"People ({len(detail['personas'])}):")
    for persona in detail["personas"]:
        note = f"  {_plain(persona['reach_note'])}" if persona.get("reach_note") else ""
        typer.echo(f"  {_plain(persona['id'])}  {_persona_name(persona)}{note}")
    _hidden_notice(hidden)
    typer.echo("source: server")


def _set_change(body: dict, as_json: bool, verb: str) -> None:
    if _emit(body, as_json):
        return
    typer.echo(f"{verb}: {_set_line(body)}")
    typer.echo("source: server")


@sets_app.command("create")
def create_set(
    title: str = typer.Argument(..., help="Title of the new set"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create an empty set."""
    _set_change(_ok(api_post(f"{_BASE}/sets", json={"title": title}), 201), as_json, "Created")


@sets_app.command("rename")
def rename_set(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    title: str = typer.Argument(..., help="The new title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Give a set a new title."""
    set_id = _resolve_set(set_ref)
    body = _ok(api_patch(f"{_BASE}/sets/{encode_segment(set_id)}", json={"title": title}))
    _set_change(body, as_json, "Renamed")


@sets_app.command("archive")
def archive_set(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Archive a set; it keeps its history."""
    set_id = _resolve_set(set_ref)
    _set_change(_ok(api_post(f"{_BASE}/sets/{encode_segment(set_id)}/archive")), as_json, "Archived")


@sets_app.command("unarchive")
def unarchive_set(
    set_ref: str = typer.Argument(..., metavar="SET", help="Archived set id or exact title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Bring an archived set back."""
    set_id = _resolve_set(set_ref, archived=True)
    _set_change(_ok(api_post(f"{_BASE}/sets/{encode_segment(set_id)}/unarchive")), as_json, "Unarchived")


@sets_app.command("pin")
def pin_set(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Pin a set so its score shows in the Brain menu."""
    set_id = _resolve_set(set_ref)
    _set_change(_ok(api_post(f"{_BASE}/sets/{encode_segment(set_id)}/pin")), as_json, "Pinned")


def _saved_question(body: dict, personas: list[dict], as_json: bool, verb: str) -> None:
    if _emit(body, as_json):
        _checks_report(body, personas, False)
        return
    typer.echo(f"{verb}: {_plain(body['id'])}  {_plain(body['question'])}")
    _checks_report(body, personas, True)
    typer.echo("source: server")


@questions_app.command("add")
def add_question(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    question: str = typer.Argument(..., help="The question to ask"),
    expected: str | None = typer.Option(None, "--expected", help="Expected answer in plain words, or - for stdin"),
    per_person: list[str] = typer.Option(
        [], "--per-person", help="PERSONA=TEXT, a different expected answer for one person (repeatable)"
    ),
    asked_as: list[str] = typer.Option(
        [], "--asked-as", help="Persona label or id that asks it (repeatable; default every persona)"
    ),
    should_use: str | None = typer.Option(None, "--should-use", help="Name of the certified query or metric to use"),
    repeats: int = typer.Option(1, "--repeats", min=1, max=5, help="Times each person is asked, 1 to 5"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a question with its expected answer.

    The server turns each expected answer into the checks a run grades, and the checks are printed
    after saving. Text with nothing checkable is refused. Sets live only on the server.
    """
    set_id = _resolve_set(set_ref)
    personas = _set_detail(set_id)["personas"]
    asked = [_match_persona(ref, personas) for ref in asked_as] or [p["id"] for p in personas]
    body: dict[str, Any] = {
        "question": question,
        "persona_ids": asked,
        "per_persona": _per_person(per_person, personas),
        "repeats": repeats,
    }
    if expected is not None:
        body["expected_text"] = _answer_text(expected)
    if should_use is not None:
        body["trusted_path"] = _should_use(should_use)
    saved = _ok(api_post(f"{_BASE}/sets/{encode_segment(set_id)}/questions", json=body, timeout=_SAVE_TIMEOUT_S), 201)
    _saved_question(saved, personas, as_json, "Added")


@questions_app.command("edit")
def edit_question(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    question_id: str = typer.Argument(..., help="The question's id"),
    new_question: str | None = typer.Option(None, "--question", help="The new question text"),
    expected: str | None = typer.Option(None, "--expected", help="Expected answer for every asked person, or -"),
    per_person: list[str] = typer.Option([], "--per-person", help="PERSONA=TEXT for one person (repeatable)"),
    asked_as: list[str] = typer.Option(
        [], "--asked-as", help="Persona label or id that asks it (repeatable); people left out stop asking it"
    ),
    should_use: str | None = typer.Option(None, "--should-use", help="Name of the certified query or metric to use"),
    repeats: int | None = typer.Option(None, "--repeats", min=1, max=5, help="Times each person is asked, 1 to 5"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change a question or its expected answers.

    Fields you leave out stay as they are. A save is refused with expectation_changed when
    someone else changed the same expected answer first; run it again after looking at the set.
    """
    set_id = _resolve_set(set_ref)
    detail = _set_detail(set_id)
    personas = detail["personas"]
    current = next((q for q in detail["questions"] if q["id"] == question_id), None)
    if current is None:
        known = "\n".join(f"  {_plain(q['id'])}  {_plain(q['question'])}" for q in detail["questions"]) or "  none"
        raise _stop(f"No question {_plain(question_id)!r} in this set. Questions:\n{known}")
    existing = {e["persona_id"]: e for e in current["expectations"]}
    asked = [_match_persona(ref, personas) for ref in asked_as] or list(existing)
    chosen = _per_person(per_person, personas)
    body: dict[str, Any] = {"question": new_question if new_question is not None else current["question"]}
    body["persona_ids"] = asked
    body["remove_persona_ids"] = [
        pid for pid in existing if pid not in asked and not existing[pid].get("content_hidden")
    ]
    answers = {
        pid: existing[pid]["expected_text"]
        for pid in asked
        if pid in existing and not existing[pid].get("content_hidden")
    }
    if expected is not None:
        text = _answer_text(expected)
        viewable = {p["id"] for p in personas if p.get("may_view", True)}
        answers.update({pid: text for pid in asked if pid in viewable})
    answers.update(chosen)
    body["per_persona"] = answers
    body["versions"] = {
        pid: existing[pid]["version"]
        for pid, text in answers.items()
        if pid in existing and existing[pid].get("expected_text") != text
    }
    if repeats is not None:
        body["repeats"] = repeats
    if should_use is not None:
        body["trusted_path"] = _should_use(should_use)
    saved = _ok(api_patch(f"{_BASE}/questions/{encode_segment(question_id)}", json=body, timeout=_SAVE_TIMEOUT_S))
    _saved_question(saved, personas, as_json, "Saved")


@questions_app.command("remove")
def remove_question(
    question_id: str = typer.Argument(..., help="The question's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Remove a question; past runs keep it."""
    _ok(api_delete(f"{_BASE}/questions/{encode_segment(question_id)}"), 204)
    if _emit({"removed_question": question_id}, as_json):
        return
    typer.echo(f"Removed question {_plain(question_id)}")
    typer.echo("source: server")


@questions_app.command("reorder")
def reorder_questions(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    question_ids: list[str] = typer.Argument(..., metavar="QUESTION_ID...", help="Every question id, in the new order"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Put the questions of a set in a new order.

    List every question of the set once. Reordering is only available here and in the API.
    """
    set_id = _resolve_set(set_ref)
    _ok(api_post(f"{_BASE}/sets/{encode_segment(set_id)}/questions/reorder", json={"ids": question_ids}), 204)
    if _emit({"set_id": set_id, "ids": question_ids}, as_json):
        return
    typer.echo(f"Reordered {len(question_ids)} questions")
    typer.echo("source: server")


@personas_app.command("add")
def add_persona(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    user: str = typer.Argument(..., help="User id or email"),
    label: str | None = typer.Option(None, "--label", help="Name shown in place of the user id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a person whose access a run answers with.

    You can add only people you may view as; a deactivated account, a service account or a
    protected account is refused.
    """
    set_id = _resolve_set(set_ref)
    body: dict[str, Any] = {"user_id": resolve_user_id(user)}
    if label is not None:
        body["label"] = label
    created = _ok(api_post(f"{_BASE}/sets/{encode_segment(set_id)}/personas", json=body), 201)
    reason = created.get("run_blocked_reason")
    if reason:
        typer.echo(f"Warning: {_plain(reason)}", err=True)
    if _emit(created, as_json):
        return
    typer.echo(f"Added person: {_plain(created['id'])}  {_persona_name(created)}")
    typer.echo("source: server")


@personas_app.command("remove")
def remove_persona(
    persona_id: str = typer.Argument(..., help="The persona's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Remove a person from their set; their expected answers stay for past runs."""
    _ok(api_delete(f"{_BASE}/personas/{encode_segment(persona_id)}"), 204)
    if _emit({"removed_persona": persona_id}, as_json):
        return
    typer.echo(f"Removed person {_plain(persona_id)}")
    typer.echo("source: server")
