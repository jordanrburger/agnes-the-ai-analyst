from __future__ import annotations

from dataclasses import dataclass

from app.artifacts import pages

TOP = "top"
FRAMED = "framed"
INERT = "inert"


@dataclass(frozen=True)
class EmbedPlan:
    tail: bytes = b""
    google_frames: bool = False


NO_EMBEDS = EmbedPlan()


def embeds_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_embeds"))


def google_frames_allowed(artifact: dict | None, *, inert: bool = False) -> bool:
    if inert or not embeds_enabled():
        return False
    if artifact is None:
        return True
    if (artifact.get("data_mode") or "none") != "none":
        return False
    return not bool(artifact.get("form_responses"))


def embed_plan(
    artifact: dict | None,
    *,
    reader_origin: str,
    mode: str = TOP,
    parent_origin: str = "",
    inert: bool = False,
) -> EmbedPlan:
    if not embeds_enabled():
        return NO_EMBEDS
    google = google_frames_allowed(artifact, inert=inert)
    tag = pages.embeds_script_tag(
        mode=INERT if inert else mode,
        google=google,
        google_off="preview" if inert else "live-data",
        parent_origin=parent_origin,
        player=f"{reader_origin}/_embed/play",
    )
    return EmbedPlan(tail=("\n" + tag).encode("utf-8"), google_frames=google)
