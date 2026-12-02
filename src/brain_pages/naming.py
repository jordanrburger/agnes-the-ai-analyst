from __future__ import annotations

import hashlib
from typing import Any

from src.brain_pages.assign import clean_slug
from src.brain_pages.audience import Audience, audience_tag

HOME_SLUG = "~home"
HOME_TITLE = "Brain"
SEP = "~"
TITLE_SEP = " · "
COMPANY_TITLE = "Company"
GENERAL_PAGE_SLUG = "~general"

Ref = tuple[str, str]


def area_slug(subject: str, audience: Audience) -> str:
    return f"{subject}{SEP}{audience_tag(audience)}"


def home_slug(audience: Audience) -> str:
    return HOME_SLUG if audience.everyone else f"{HOME_SLUG}{SEP}{audience_tag(audience)}"


def brain_name(audience: Audience, domain_names: dict[str, str]) -> str:
    if audience.everyone:
        return COMPANY_TITLE
    domain_id = audience.domain_id or ""
    return " ".join(str(domain_names.get(domain_id) or domain_id).split())


def space_title(audience: Audience, domain_names: dict[str, str]) -> str:
    return HOME_TITLE + TITLE_SEP + brain_name(audience, domain_names)


def is_home(slug: str) -> bool:
    return slug == HOME_SLUG or slug.startswith(HOME_SLUG + SEP)


def is_general_page(topic: dict) -> bool:
    return str(topic.get("slug") or "") == GENERAL_PAGE_SLUG


def subject_of(slug: str) -> str:
    return slug.split(SEP, 1)[0]


def tag_of(slug: str) -> str:
    return slug.split(SEP, 1)[1] if SEP in slug else ""


def humanize(slug: str) -> str:
    return slug.replace("-", " ").capitalize()


def parse_ref(text: Any) -> Ref | None:
    area, _, topic = str(text or "").partition("/")
    a, t = clean_slug(area), clean_slug(topic)
    return (a, t) if a and t else None


def digest(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
