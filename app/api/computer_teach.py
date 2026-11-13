from __future__ import annotations

import io
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, Response
from fastapi.datastructures import UploadFile
from pydantic import BaseModel, Field

from app.api.computers import (
    _caller,
    _reader,
    owned_computer,
    require_computer_browser_enabled,
    require_computers_enabled,
)
from app.auth.dependencies import _get_db
from app.auth.human_witnessed import deny_non_human
from src.computers import teach
from src.computers.config import teach_enabled
from src.computers.errors import ComputerError

router = APIRouter(tags=["computers"])


def require_computer_teach_enabled() -> None:
    if not teach_enabled():
        raise HTTPException(status_code=404, detail="computer_teach_disabled")


_OWNER_GATES = [
    Depends(require_computers_enabled),
    Depends(require_computer_browser_enabled),
    Depends(require_computer_teach_enabled),
]
_EXTENSION_GATES = [Depends(require_computer_teach_enabled)]


@contextmanager
def _mapped() -> Iterator[None]:
    try:
        yield
    except ComputerError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


class RecordingOut(BaseModel):
    id: str
    computer_id: str
    status: str = Field(
        description="`recording`, `stopped` (steps kept, no skill yet) or `drafted` (saved as a skill)."
    )
    stop_reason: str | None = Field(default=None, description="`owner`, `hand_back`, `time_cap` or `step_cap`.")
    step_count: int
    max_steps: int
    max_minutes: int
    started_at: str
    stopped_at: str | None = None
    skill_name: str | None = None
    skill_entity_id: str | None = None
    test_status: str = Field(description="`none`, `running`, `passed` or `failed`.")
    test_report: list[dict[str, Any]] = Field(default_factory=list)
    extension_connected: bool | None = Field(
        default=None, description="The recorder in the computer's browser answered in the last minute."
    )


class RecordingDetailOut(RecordingOut):
    steps: list[dict[str, Any]] = Field(default_factory=list, description="The steps without their snapshots.")


class StopBody(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]{0,63}$")
    description: str = Field(
        default="",
        max_length=300,
        description="When to use the skill; at least 60 characters, or leave empty for a generated one.",
    )
    recording_id: str = Field(default="", max_length=64)


class NeedsLoginOut(BaseModel):
    origin: str
    saved: bool = Field(description="The computer has a saved login for this site.")


class DraftOut(BaseModel):
    recording: RecordingOut
    skill_id: str = Field(description="The Library entity id of the private draft skill.")
    skill_name: str
    visibility_status: str | None = None
    boundaries: list[str]
    needs_logins: list[NeedsLoginOut]
    hint: str


class ExtensionStateOut(BaseModel):
    recording: bool
    recording_id: str | None = None
    recording_key: str | None = Field(default=None, description="Delivered once, to the first poll after a start.")
    command: dict[str, Any] | None = None


class StepsBody(BaseModel):
    steps: list[dict[str, Any]] = Field(default_factory=list, max_length=teach.MAX_BATCH)


class StepsOut(BaseModel):
    recording: bool
    accepted: int


class ResultBody(BaseModel):
    recording_id: str = Field(min_length=1, max_length=64)
    nonce: str = Field(min_length=1, max_length=64)
    index: int = Field(ge=0, le=teach.MAX_STEPS)
    ok: bool
    error: str | None = Field(default=None, max_length=64)


@router.post(
    "/api/v1/computers/{computer_id}/teach/start",
    response_model=RecordingOut,
    status_code=201,
    dependencies=_OWNER_GATES,
)
def teach_start(computer_id: str, request: Request, user: dict = Depends(_caller)) -> dict:
    """Start recording a task: the browser in the computer reports the owner's navigations, clicks and typed text as steps, each with the page's accessibility snapshot, never a screenshot and never a password. The owner must hold the screen (`POST .../take-control`), `409 screen_not_held` otherwise; `409 recording_in_progress` when one is open. A recording stops after 15 minutes or 200 steps, or when the owner hands the computer back. `extension_connected` says whether the recorder in the browser answers; it needs the computer's browser to be open in a conversation. Only the computer's owner, signed in as a person. Audited as `computer.teach_start`."""
    deny_non_human(user, request, what="Teaching a task")
    with _mapped():
        computer = owned_computer(computer_id, user)
        row = teach.start(computer, user)
        return {**teach.public(row), "extension_connected": teach.extension_connected(computer["id"])}


@router.post(
    "/api/v1/computers/{computer_id}/teach/stop",
    response_model=DraftOut,
    status_code=201,
    dependencies=_OWNER_GATES,
)
async def teach_stop(
    computer_id: str,
    body: StopBody,
    background_tasks: BackgroundTasks,
    request: Request,
    user: dict = Depends(_caller),
    conn: Any = Depends(_get_db),
) -> dict:
    """Stop the open recording, or take the stopped one named by `recording_id` (needed when none is open: `409 recording_required`, whose message names the one the computer offers), and save it as a private draft skill in the owner's Library: a `SKILL.md` with `boundaries:` (the sites it used) and `needs_logins:` (the sites that asked for a sign-in, each reported with whether the computer has a saved login for it) and a `steps.json` next to it. The skill is private until the owner publishes it (`agnes store update <id> --access everyone`). `name` is lowercase letters, digits and dashes; `409` for a name the owner already uses, `409 nothing_recorded` for an empty recording. Only the computer's owner, signed in as a person. Audited as `computer.teach_stop`."""
    from app.api import store

    deny_non_human(user, request, what="Saving a taught task")
    with _mapped():
        computer = owned_computer(computer_id, user)
        row = teach.finish(teach.stoppable(computer, body.recording_id or None))
        description = body.description.strip() or (
            f"Use when asked to repeat the task taught as {body.name}: it performs the recorded steps in the "
            "computer's browser, in order, and reports each step."
        )
        bundle = teach.build_bundle(row, body.name, description, computer["id"])
    upload = UploadFile(file=io.BytesIO(bundle["zip"]), filename=f"{body.name}.zip")
    entity = await store.create_entity(
        background_tasks,
        request,
        file=upload,
        type="skill",
        name=body.name,
        description=description,
        category=None,
        video_url=None,
        title=None,
        tagline=None,
        photo=None,
        docs=[],
        access="private",
        publisher_kind="user",
        user=user,
        conn=conn,
    )
    with _mapped():
        saved = teach.mark_drafted(row["id"], body.name, entity.id)
    return {
        "recording": teach.public(saved or row),
        "skill_id": entity.id,
        "skill_name": body.name,
        "visibility_status": entity.visibility_status,
        "boundaries": bundle["boundaries"],
        "needs_logins": bundle["needs_logins"],
        "hint": f"Test it with `agnes computer teach test {computer['id']} {row['id']}`, then publish it with "
        f"`agnes store update {entity.id} --access everyone`.",
    }


@router.get(
    "/api/v1/computers/{computer_id}/teach",
    response_model=list[RecordingOut],
    dependencies=_OWNER_GATES,
)
def teach_list(computer_id: str, user: dict = Depends(_reader)) -> list[dict]:
    """List the recordings of a computer, newest first, with their state, draft skill and last test result. Only the computer's owner."""
    with _mapped():
        return teach.list_for(owned_computer(computer_id, user))


@router.get(
    "/api/v1/computers/{computer_id}/teach/{recording_id}",
    response_model=RecordingDetailOut,
    dependencies=_OWNER_GATES,
)
def teach_show(computer_id: str, recording_id: str, user: dict = Depends(_reader)) -> dict:
    """Show one recording: its steps in words (snapshots are kept in the draft skill's `steps.json`, not returned) and the test report, one entry per step with `passed`, `failed` or `skipped`. Only the computer's owner. `404 recording_not_found`."""
    with _mapped():
        computer = owned_computer(computer_id, user)
        return teach.public(teach.get_for(computer, recording_id), steps=True)


@router.post(
    "/api/v1/computers/{computer_id}/teach/{recording_id}/test",
    response_model=RecordingOut,
    status_code=202,
    dependencies=_OWNER_GATES,
)
def teach_test(
    computer_id: str,
    recording_id: str,
    background_tasks: BackgroundTasks,
    request: Request,
    user: dict = Depends(_caller),
) -> dict:
    """Run a recording's steps in the computer's browser and report each one. The answer is `202` with `test_status: running`; read `GET .../teach/{recording_id}` for the report: each step `passed` or `failed`, the run stops at the first failure and marks the rest `skipped`. A sign-in step is done with the computer's saved login. The steps replay through the recorder in the browser, so the computer must be running with its browser open in a conversation (`409 extension_not_connected`). `409 test_in_progress|recording_in_progress|computer_not_running`. Only the computer's owner, signed in as a person. Audited as `computer.teach_test`."""
    deny_non_human(user, request, what="Testing a taught task")
    with _mapped():
        computer = owned_computer(computer_id, user)
        row = teach.finish(teach.get_for(computer, recording_id))
        started, nonce = teach.begin_test(computer, row)
    background_tasks.add_task(teach.run_test, computer, row, str(user["id"]), nonce)
    return teach.public(started)


@router.get(
    "/api/v1/computers/{computer_id}/teach/extension/poll",
    response_model=ExtensionStateOut,
    dependencies=_EXTENSION_GATES,
)
async def extension_poll(
    computer_id: str,
    recording: bool = Query(default=False),
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
) -> dict:
    """Wait up to 20 seconds for a change in whether the computer is being recorded, or a test step to replay, and answer it. Called only by the recorder inside the computer's browser, authenticated by the computer's own credential (`X-Agnes-Computer-Token`); `recording` is what the recorder believes now. No person or agent calls it. `403 extension_token_invalid`."""
    with _mapped():
        return await teach.next_command(computer_id, token, recording)


@router.post(
    "/api/v1/computers/{computer_id}/teach/extension/steps",
    response_model=StepsOut,
    dependencies=_EXTENSION_GATES,
)
def extension_steps(
    computer_id: str,
    body: StepsBody,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
    recording_key: str = Header(default="", alias="X-Agnes-Recording-Key", max_length=200),
) -> dict:
    """Receive a batch of recorded steps from the recorder inside the computer's browser. Called only by the recorder, authenticated by the computer's own credential and the one-time key of the open recording (`X-Agnes-Recording-Key`, `403 recording_key_invalid`; `409 screen_not_held` once the owner hands back). Agnes keeps the allowed fields only, trims each page snapshot, hides saved passwords, and stops the recording at 200 steps or 15 minutes; `recording: false` tells the recorder to stop. `403 extension_token_invalid`."""
    with _mapped():
        return teach.ingest(computer_id, token, recording_key, body.steps)


@router.post(
    "/api/v1/computers/{computer_id}/teach/extension/result",
    status_code=204,
    dependencies=_EXTENSION_GATES,
)
def extension_result(
    computer_id: str,
    body: ResultBody,
    token: str = Header(default="", alias="X-Agnes-Computer-Token", max_length=200),
) -> Response:
    """Tell Agnes how a replayed test step ended: ok, or an error code. Called only by the recorder inside the computer's browser, authenticated by the computer's own credential. `403 extension_token_invalid`."""
    with _mapped():
        teach.report_result(computer_id, token, body.recording_id, body.nonce, body.index, body.ok, body.error)
    return Response(status_code=204)
