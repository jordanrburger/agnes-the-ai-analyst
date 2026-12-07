from __future__ import annotations

import functools
import json
import re
import time
from typing import Any
from uuid import uuid4

import httpx
import typer

from cli.api_paths import encode_segment
from cli.client import (
    AgnesTransportError,
    api_delete,
    api_get,
    api_patch,
    api_post,
    api_put,
    error_detail,
    error_detail_object,
)
from cli.commands.admin_artifacts import resolve_user_id
from cli.lib.numbers import FiniteFloat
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
runs_app = typer.Typer(help="List, follow and cancel runs of a set.", no_args_is_help=True)
drift_app = typer.Typer(help="Decide on answers whose figure changed.", no_args_is_help=True)
brain_score_app.add_typer(personas_app, name="personas")
brain_score_app.add_typer(runs_app, name="runs")
brain_score_app.add_typer(drift_app, name="drift")
story_app = typer.Typer(
    help="Give a set a story its runs play before the questions.",
    no_args_is_help=True,
)
brain_score_app.add_typer(story_app, name="story")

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


def _resolve_set(ref: str, archived: bool | None = False) -> str:
    wanted = ref.strip()
    flags = (False, True) if archived is None else (archived,)
    rows = [
        r
        for flag in flags
        for r in _ok(api_get(f"{_BASE}/sets", params={"archived": "true" if flag else "false"}))["data"]
    ]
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


_POLL_SECONDS = 5.0
_WAIT_SECONDS = 6 * 3600
_POLL_RETRIES = 3
_ACTIVE = ("queued", "running")
_SERVER_ONLY_HELP = "Runs live only on the server, so there is no --scope; the output says source: server."


def run_exit_code(run: dict, breakdown: dict | None) -> int:
    if int(run.get("leaks") or 0) > 0 or int((breakdown or {}).get("leaks") or 0) > 0:
        return 1
    return 0 if run.get("status") == "finished" else 2


class _Verdict(typer.Exit):
    pass


def _verdict(code: int) -> _Verdict:
    return _Verdict(code)


def _refusals_exit_two(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except _Verdict:
            raise
        except typer.Exit as stop:
            raise typer.Exit(2 if stop.exit_code == 1 else stop.exit_code) from None
        except (AgnesTransportError, httpx.HTTPError) as err:
            typer.echo(f"Failed: {_plain(getattr(err, 'user_message', None) or err)}", err=True)
            raise typer.Exit(2) from None

    return wrapper


def _usd(value: Any) -> str:
    return "unknown" if value is None else f"${float(value):.2f}"


def _fraction(pair: list[int]) -> str:
    return f"{pair[0]}/{pair[1]}" if len(pair) == 2 else "none"


def _run_line(run: dict) -> str:
    score = "no score" if run.get("score") is None else f"score {run['score']}"
    done = run["coverage"]
    parts = [
        _plain(run["id"]),
        _plain(run["status"]) + (f" ({_plain(run['stop_reason'])})" if run.get("stop_reason") else ""),
        score,
        f"{done['done']}/{done['planned']} answers",
        f"{run['leaks']} leaks",
        f"{run['open_drifts']} changed figures open",
        f"cost {_usd(run.get('cost_usd'))} of {_usd(run.get('budget_usd'))}",
    ]
    return "  ".join(parts)


def _names_of(set_id: str) -> tuple[dict[str, str], dict[str, str]]:
    detail = _set_detail(set_id)
    questions = {q["id"]: _plain(q["question"]) for q in detail["questions"]}
    people = {p["id"]: _persona_name(p) for p in detail["personas"]}
    return questions, people


def _grid_lines(detail: dict) -> list[str]:
    questions, people = _names_of(detail["run"]["set_id"])
    questions.update({q["id"]: _plain(q["question"]) for q in detail.get("questions") or [] if q.get("question")})
    people.update({p["id"]: _plain(p["label"]) for p in detail.get("personas") or [] if p.get("label")})
    lines = []
    for cell in detail["grid"]:
        who = people.get(cell["persona_id"], _plain(cell["persona_id"]))
        what = questions.get(cell["question_id"], _plain(cell["question_id"]))
        grade = cell["grade"] or cell["status"]
        extras = [f"path {_plain(cell['path'])}"] if cell.get("path") else []
        if cell.get("leak"):
            extras.append("LEAK")
        if cell.get("change"):
            extras.append(_plain(cell["change"]))
        tail = f"  ({', '.join(extras)})" if extras else ""
        attempt = f"  {_plain(cell['attempt_id'])}" if cell.get("attempt_id") else ""
        lines.append(f"  {who}: {what}: {_plain(grade)}{tail}{attempt}")
    return lines


def _breakdown_lines(breakdown: dict | None) -> list[str]:
    if breakdown is None:
        return []
    lines = [
        f"Coverage {_fraction(breakdown['coverage'])}, right {_fraction(breakdown['right'])}, "
        f"trusted path {_fraction(breakdown['trusted'])}, access {_fraction(breakdown['access'])}, "
        f"leaks {breakdown['leaks']}"
    ]
    if breakdown.get("change") is not None:
        lines.append(f"Change since the previous run: {breakdown['change']:+d}")
    if breakdown.get("median_steps") is not None:
        lines.append(f"Median steps {breakdown['median_steps']}, cost {_usd(breakdown['cost_usd'])}")
    return lines


def _echo_run(detail: dict, as_json: bool) -> int:
    run, breakdown = detail["run"], detail.get("breakdown")
    code = run_exit_code(run, breakdown)
    if _emit(detail, as_json):
        return code
    typer.echo(_run_line(run))
    for line in _breakdown_lines(breakdown):
        typer.echo(line)
    for line in _grid_lines(detail):
        typer.echo(line)
    for line in _story_result_lines(detail.get("story")):
        typer.echo(line)
    typer.echo("source: server")
    return code


_STORY_MODES = {
    "live": "live",
    "record": "live, recorded for later runs",
    "replay": "replayed from its recording, no model calls",
}


def _story_result_lines(story: dict | None) -> list[str]:
    if not story:
        return []
    line = f"Story ({_STORY_MODES.get(str(story.get('mode') or 'live'), 'live')}): {story['checks_ok']} of {story['checks_total']} checks right"
    if story.get("first_failed_step"):
        line += f", first failed step: {_plain(story['first_failed_step'])}"
    if story.get("not_checked"):
        line += f", {story['not_checked']} not checked yet"
    if story.get("recording_mismatches"):
        line += f", {story['recording_mismatches']} chats did not match the recording (record the story again)"
    lines = [line]
    for step in story.get("steps") or []:
        for check in step.get("checks") or []:
            if check.get("ok") is False:
                lines.append(f"  step {step['position'] + 1}: {_plain(json.dumps(check['check']))} not met")
    return lines


def _get_run(run_id: str) -> dict:
    return _ok(api_get(f"{_BASE}/runs/{encode_segment(run_id)}"))


def _blocked_lines(blocked: list[dict]) -> list[str]:
    return [f"  left out: {_plain(b['label'])}: {_plain(b['reason'])}" for b in blocked]


def _wait(run_id: str) -> dict:
    deadline = time.monotonic() + _WAIT_SECONDS
    seen = None
    failures = 0
    while True:
        try:
            detail = _get_run(run_id)
            failures = 0
        except (typer.Exit, AgnesTransportError, httpx.HTTPError):
            failures += 1
            if failures >= _POLL_RETRIES:
                typer.echo(f"The run goes on: agnes brain-score runs show {_plain(run_id)}", err=True)
                raise typer.Exit(2) from None
            time.sleep(_POLL_SECONDS)
            continue
        run = detail["run"]
        if run["status"] not in _ACTIVE:
            return detail
        progress = (run["status"], run["coverage"]["done"])
        if progress != seen:
            seen = progress
            typer.echo(
                f"{_plain(run['status'])}: {run['coverage']['done']}/{run['coverage']['planned']} answers, "
                f"cost {_usd(run.get('cost_usd'))}",
                err=True,
            )
        if time.monotonic() >= deadline:
            typer.echo(f"Still going after 6 hours: agnes brain-score runs show {_plain(run_id)}", err=True)
            raise typer.Exit(2)
        time.sleep(_POLL_SECONDS)


@brain_score_app.command("run")
@_refusals_exit_two
def run_set(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    persona: list[str] = typer.Option([], "--persona", help="Persona label or id to ask as (repeatable; default all)"),
    budget: float | None = typer.Option(
        None,
        "--budget",
        parser=FiniteFloat(minimum=0.01, maximum=10000),
        metavar="USD",
        help="Stop the run at this cost in USD, 0.01 to 10000 (default: the server's default budget)",
    ),
    yes: bool = typer.Option(False, "--yes", help="Start the run; without it only the estimate is shown"),
    story: str | None = typer.Option(
        None,
        "--story",
        metavar="live|record",
        help="live: play the set's story with the model even when it has a recording; "
        "record: play it live and keep its model answers for later runs (default: replay a recording if one "
        "matches the story, else live)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Price a run of a set, or with --yes start it and wait for its result.

    Without --yes it shows the answers it would ask, the estimate and the people left out, and starts nothing.
    With --yes it starts a paid run and waits up to 6 hours, printing the grid when the run ends. Ctrl-C stops
    waiting; the run goes on.

    Runs live only on the server, so there is no --scope; the output says source: server.

    Exit 0 when the run finished and no answer leaked, 1 when any answer leaked, 2 when the run did not finish
    (incomplete, stopped or cancelled) or a request was refused or failed. Exit 2 is also the code of a usage
    error.
    """
    if story not in (None, "live", "record"):
        raise typer.BadParameter("Choose live or record.", param_hint="--story")
    set_id = _resolve_set(set_ref)
    body: dict[str, Any] = {}
    if persona:
        personas = _set_detail(set_id)["personas"]
        body["persona_ids"] = [_match_persona(ref, personas) for ref in persona]
    if budget is not None:
        body["budget_usd"] = budget
    if story is not None:
        body["story_mode"] = story
    url = f"{_BASE}/sets/{encode_segment(set_id)}/runs"
    if not yes:
        plan = _ok(api_post(url, json=body))
        if _emit(plan, as_json):
            return
        typer.echo(
            f"This run asks {plan['answers']} answers ({plan['questions']} questions, {plan['people']} people), "
            f"estimated {_usd(plan['estimate_usd'])} at {_usd(plan['per_answer_usd'])} each, "
            f"stopping at {_usd(plan['budget_usd'])}."
        )
        for line in _blocked_lines(plan["blocked_personas"]):
            typer.echo(line)
        if plan.get("story"):
            typer.echo(
                f"It first plays the set's story ({_STORY_MODES[plan['story']['mode']]}): "
                f"{plan['story']['chats']} chats, estimated {_usd(plan['story']['estimate_usd'])} of the total."
            )
        typer.echo("Run it with --yes")
        typer.echo("source: server")
        return
    try:
        started = _ok(api_post(url, json={**body, "confirm": True, "idempotency_key": uuid4().hex}), 202)
    except KeyboardInterrupt:
        typer.echo(f"A run may have started: agnes brain-score runs list {_plain(set_ref)}", err=True)
        raise typer.Exit(2) from None
    run_id = started["run_id"]
    typer.echo(f"Started run {_plain(run_id)}", err=True)
    try:
        detail = _wait(run_id)
    except KeyboardInterrupt:
        typer.echo(f"The run goes on: agnes brain-score runs show {_plain(run_id)}", err=True)
        raise typer.Exit(2) from None
    raise _verdict(_echo_run(detail, as_json))


@runs_app.command("list")
def list_runs(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Most runs to show, 1 to 100"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the runs of a set, newest first.

    Runs live only on the server, so there is no --scope; the output says source: server.
    """
    set_id = _resolve_set(set_ref, archived=None)
    body = _ok(api_get(f"{_BASE}/sets/{encode_segment(set_id)}/runs", params={"limit": limit}))
    if _emit(body, as_json):
        return
    if not body["data"]:
        typer.echo("No runs yet.")
    for run in body["data"]:
        typer.echo(_run_line(run))
    if body.get("has_more"):
        typer.echo("More runs exist; raise --limit.")
    typer.echo("source: server")


def _attempt_lines(attempt: dict) -> list[str]:
    head = (
        f"Answer {_plain(attempt['id'])}: {_plain(attempt['status'])}, grade {_plain(attempt['answer_grade'])}, "
        f"path {_plain(attempt['path_grade'])}, steps {'unknown' if attempt['steps'] is None else attempt['steps']}, "
        f"cost {_usd(attempt['cost_usd'])}"
    )
    lines = [head]
    if attempt.get("drift_state"):
        lines.append(f"Changed figure: {_plain(attempt['drift_state'])}")
    if attempt.get("error"):
        lines.append(f"Error: {_plain(attempt['error'])}")
    if attempt.get("content_hidden"):
        lines.append("content hidden")
        return lines
    for key, title in (("expected_text", "Expected"), ("answer", "Answer")):
        if attempt.get(key) is not None:
            lines.append(f"{title}: {_block(attempt[key])}")
    if attempt.get("error_message"):
        lines.append(f"Error message: {_block(attempt['error_message'])}")
    if attempt.get("leaked"):
        lines.append("Leaked: " + ", ".join(_plain(x) for x in attempt["leaked"]))
    if attempt.get("drift"):
        lines.append(f"Drift: {_plain(json.dumps(attempt['drift'], default=str))}")
    diagnosis = attempt.get("diagnosis")
    if diagnosis:
        lines.append(f"Diagnosis ({_plain(diagnosis['gap_kind'])}): {_block(diagnosis['explanation'])}")
        lines.append(f"Suggested fix: {_block(diagnosis['suggested_fix'])}")
    return lines


@runs_app.command("show")
@_refusals_exit_two
def show_run(
    run_id: str = typer.Argument(..., metavar="RUN", help="The run's id"),
    attempt: str | None = typer.Option(None, "--attempt", help="Show one answer of the run instead of the grid"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show a run with its score and a grid of questions by people.

    With --attempt it shows that answer, with its expected answer, leaks and diagnosis. Content is hidden
    for people you may not view as.

    Runs live only on the server, so there is no --scope; the output says source: server.

    Exit 0 when the run finished and no answer leaked, 1 when any answer leaked, 2 when the run did not finish
    or a request was refused or failed. Exit 2 is also the code of a usage error.
    """
    detail = _get_run(run_id)
    if attempt is None:
        raise _verdict(_echo_run(detail, as_json))
    code = run_exit_code(detail["run"], detail.get("breakdown"))
    body = _ok(api_get(f"{_BASE}/attempts/{encode_segment(attempt)}"))
    if body.get("run_id") != detail["run"]["id"]:
        raise _stop(f"Answer {_plain(attempt)} does not belong to run {_plain(run_id)}.")
    if body.get("content_hidden"):
        typer.echo("content hidden: you may not view as this person.", err=True)
    if _emit(body, as_json):
        raise _verdict(code)
    for line in _attempt_lines(body):
        typer.echo(line)
    typer.echo("source: server")
    raise _verdict(code)


@runs_app.command("cancel")
def cancel_run(
    run_id: str = typer.Argument(..., metavar="RUN", help="The run's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Cancel a queued or running run.

    A run that already ended is left as it is and its status is shown.
    """
    body = _ok(api_post(f"{_BASE}/runs/{encode_segment(run_id)}/cancel"))
    if _emit(body, as_json):
        return
    if body["cancelled"]:
        typer.echo(f"Cancelled run {_plain(body['run_id'])}")
    else:
        typer.echo(f"Run {_plain(body['run_id'])} already ended: {_plain(body['status'])}")
    typer.echo("source: server")


def _leaking(detail: dict) -> set[tuple[str, str]]:
    return {(c["question_id"], c["persona_id"]) for c in detail["grid"] if c["leak"]}


def _compare_exit(body: dict) -> int:
    if not body["comparable"] or not body.get("against"):
        return 2
    now = _leaking(_get_run(body["run"]["id"]))
    before = _leaking(_get_run(body["against"]["id"]))
    return 1 if now - before else 0


@brain_score_app.command("compare")
@_refusals_exit_two
def compare(
    run_id: str = typer.Argument(..., metavar="RUN", help="The run to look at"),
    against: str | None = typer.Option(
        None, "--against", help="Run to compare with (default: the previous finished run)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the answers whose grade changed between two runs.

    Two runs compare only when both finished with a score on the same questions and people. Answers of people
    you may not view as are marked content hidden.

    Runs live only on the server, so there is no --scope; the output says source: server.

    Exit 0 when comparable and no answer newly leaks, 1 when an answer leaks now that did not before, 2 when the
    runs are not comparable or a request was refused or failed. Exit 2 is also the code of a usage error.
    """
    params = {"run": run_id}
    if against is not None:
        params["against"] = against
    body = _ok(api_get(f"{_BASE}/compare", params=params))
    code = _compare_exit(body)
    if any(c.get("content_hidden") for c in body["changes"]):
        typer.echo("content hidden: you may not view as some of these people.", err=True)
    if _emit(body, as_json):
        raise _verdict(code)
    if not body["comparable"]:
        typer.echo("Not comparable: both runs must have finished with a score on the same questions and people.")
    else:
        questions, people = _names_of(body["run"]["set_id"])
        if not body["changes"]:
            typer.echo("No answer changed grade.")
        for change in body["changes"]:
            who = people.get(change["persona_id"], _plain(change["persona_id"]))
            what = questions.get(change["question_id"], _plain(change["question_id"]))
            typer.echo(f"{who}: {what}: {_plain(change['from'])} -> {_plain(change['to'])}")
            if change.get("content_hidden"):
                typer.echo("  content hidden")
            else:
                typer.echo(f"  before: {_block(change.get('from_answer'))}")
                typer.echo(f"  now: {_block(change.get('to_answer'))}")
    typer.echo("source: server")
    raise _verdict(code)


def _decide(attempt_id: str, action: str, version: int, as_json: bool) -> None:
    body = _ok(
        api_post(
            f"{_BASE}/attempts/{encode_segment(attempt_id)}/drift",
            json={"action": action, "expectation_version": version},
        )
    )
    if _emit(body, as_json):
        return
    typer.echo(
        f"{'Confirmed' if action == 'confirm' else 'Rejected'}: answer {_plain(body['attempt_id'])} "
        f"is now graded {_plain(body['answer_grade'])}"
    )
    typer.echo("source: server")


@drift_app.command("confirm")
def confirm_drift(
    attempt_id: str = typer.Argument(..., metavar="ATTEMPT", help="The answer's id"),
    version: int = typer.Option(..., "--version", min=1, help="Version of the expected answer you looked at"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Accept a changed figure as the new right answer.

    The answer is graded right and the new figure is written into that person's expected answer, which is
    refused when the expected answer changed since --version. Needs your own sign-in, not a service token.
    """
    _decide(attempt_id, "confirm", version, as_json)


@drift_app.command("reject")
def reject_drift(
    attempt_id: str = typer.Argument(..., metavar="ATTEMPT", help="The answer's id"),
    version: int = typer.Option(..., "--version", min=1, help="Version of the expected answer you looked at"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Reject a changed figure: the answer is graded wrong.

    Needs your own sign-in, not a service token.
    """
    _decide(attempt_id, "reject", version, as_json)


def _story_lines(story: dict) -> list[str]:
    lines = [f"Story of {_plain(story['set_id'])} ({len(story['steps'])} steps, digest {_plain(story['digest'])[:12]})"]
    for step in story["steps"]:
        checks = len(step.get("checks") or [])
        suffix = f", {checks} checks" if checks else ""
        if step["kind"] == "chat":
            persona = step.get("persona") or {}
            name = persona.get("label") or persona.get("id")
            lines.append(
                f"  {step['position'] + 1}. chat by {_plain(name)}: {len(step.get('messages') or [])} messages{suffix}"
            )
        else:
            lines.append(f"  {step['position'] + 1}. brain up to {_plain(step.get('to'))}{suffix}")
    return lines


@story_app.command("show")
def show_story(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show a set's story.

    Stories live only on the server, so there is no --scope; the output says source: server.
    """
    set_id = _resolve_set(set_ref)
    story = _ok(api_get(f"{_BASE}/sets/{encode_segment(set_id)}/story"))
    if _emit(story, as_json):
        return
    for line in _story_lines(story):
        typer.echo(line)
    typer.echo("source: server")


def _story_loader() -> Any:
    import yaml

    class TextDates(yaml.SafeLoader):
        pass

    TextDates.yaml_implicit_resolvers = {
        first: [r for r in resolvers if r[0] != "tag:yaml.org,2002:timestamp"]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }
    return TextDates


@story_app.command("set")
def set_story(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    file: str = typer.Option(..., "--file", help="The story as YAML or JSON: a list of steps under `steps`"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace a set's story from a YAML or JSON file.

    Each step is a `chat` (persona by label or id, and its `messages`) or a `brain` step (`to`, default store),
    with optional `checks`. See `agnes brain-score story show` for the stored result.
    """
    import yaml

    try:
        with open(file, encoding="utf-8") as handle:
            document = yaml.load(handle, Loader=_story_loader())
    except (OSError, yaml.YAMLError) as exc:
        raise _stop(f"Could not read {_plain(file)}: {_plain(exc)}") from None
    if not isinstance(document, dict) or "steps" not in document:
        raise _stop("The file must hold a mapping with a `steps` list.")
    set_id = _resolve_set(set_ref)
    story = _ok(api_put(f"{_BASE}/sets/{encode_segment(set_id)}/story", json={"steps": document["steps"]}))
    if _emit(story, as_json):
        return
    for line in _story_lines(story):
        typer.echo(line)
    typer.echo("source: server")


@story_app.command("record")
@_refusals_exit_two
def record_story(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    budget: float | None = typer.Option(
        None,
        "--budget",
        parser=FiniteFloat(minimum=0.01, maximum=10000),
        metavar="USD",
        help="Stop the run at this cost in USD, 0.01 to 10000 (default: the server's default budget)",
    ),
    yes: bool = typer.Option(False, "--yes", help="Start the run; without it only the estimate is shown"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Run a set with its story played live and keep the model's answers.

    Later runs replay the recording instead of calling the model, so the story costs nothing and comes out the
    same, until the story changes or a call asks something the recording does not have. Record again after the
    Brain's prompts or models change. Same output and exit codes as `agnes brain-score run`.
    """
    run_set(set_ref, persona=[], budget=budget, yes=yes, story="record", as_json=as_json)


@story_app.command("remove")
def remove_story(
    set_ref: str = typer.Argument(..., metavar="SET", help="Set id or exact title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Remove a set's story; its runs ask only the questions again."""
    set_id = _resolve_set(set_ref)
    _ok(api_delete(f"{_BASE}/sets/{encode_segment(set_id)}/story"), 204)
    if _emit({"removed_story": set_id}, as_json):
        return
    typer.echo(f"Removed the story of {_plain(set_id)}")
    typer.echo("source: server")


@runs_app.command("purge-test-data")
def purge_test_data(
    run_id: str = typer.Argument(..., help="The run's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Delete a run's hidden test data now, not after 7 days."""
    _ok(api_delete(f"{_BASE}/runs/{encode_segment(run_id)}/test-data"), 204)
    if _emit({"purged_test_data": run_id}, as_json):
        return
    typer.echo(f"Deleted the hidden test data of run {_plain(run_id)}")
    typer.echo("source: server")
