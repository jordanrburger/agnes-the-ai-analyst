from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

SCHEMA_VERSION = 1
MAX_PAYLOAD_BYTES = 16 * 1024
MAX_FIELD_CHARS = 2000
MAX_SECTIONS = 25
MAX_METHOD_STEPS = 12
MAX_CHECKLIST_ITEMS = 25
MAX_BANNED_PHRASES = 100
MAX_VOICE_RULES = 25
MAX_VARIANTS = 6
MAX_SKILL_DESCRIPTION_CHARS = 300
BANNED_PHRASE_MIN_CHARS = 2
BANNED_PHRASE_MAX_CHARS = 80
MAX_WORDS_LIMIT = 5000
STYLE_KIND = "style"
MAX_AVOID_ENTRIES = 150
AVOID_TEXT_MAX_CHARS = 60
MAX_STYLE_RULES = 25
MAX_STYLE_EXAMPLES = 8
MIN_SENTENCE_WORDS_LIMIT = 5
MAX_SENTENCE_WORDS_LIMIT = 200
MAX_PARAGRAPH_SENTENCES_LIMIT = 200
ADVISORY_CHECKS = ("passive_voice", "progressive")
LANGUAGE_RE = re.compile(r"^[a-z]{2}$")

PRESENCE_VALUES = ("required", "optional", "when-earlier-version", "when-real-ask")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
DYNAMIC_CONTEXT_RE = re.compile(r"!`|^\s*!", re.MULTILINE)
SELECTION_PREFIX = "Use only when the user chose the "

_TOP_KEYS = {
    "schema",
    "skill",
    "purpose",
    "when_to_use",
    "when_not_to_use",
    "method",
    "lead",
    "sections",
    "hierarchy",
    "voice",
    "visuals",
    "checklist",
    "variants",
}
_STYLE_TOP_KEYS = {
    "schema",
    "kind",
    "skill",
    "purpose",
    "when_to_use",
    "when_not_to_use",
    "languages",
    "sentence",
    "paragraph",
    "avoid",
    "advisory",
    "rules",
    "examples",
    "checklist",
}
_SENTENCE_KEYS = {"max_words_in_lists", "max_words_in_paragraphs"}
_PARAGRAPH_KEYS = {"max_sentences"}
_AVOID_KEYS = {"text", "use"}
_EXAMPLE_KEYS = {"before", "after"}
_SKILL_KEYS = {"name", "title", "description"}
_METHOD_KEYS = {"step", "instruction"}
_LEAD_KEYS = {"guidance", "max_words"}
_SECTION_KEYS = {"id", "title", "answers", "presence", "max_words", "guidance", "variant"}
_VOICE_KEYS = {"rules", "banned_phrases"}
_VARIANT_KEYS = {"id", "title", "when", "adds"}


@dataclass
class PayloadError(ValueError):
    findings: list[dict[str, str]] = field(default_factory=list)

    def __str__(self) -> str:
        return "; ".join(f"{f['path']}: {f['message']}" for f in self.findings)


class _Collector:
    def __init__(self) -> None:
        self.findings: list[dict[str, str]] = []

    def add(self, path: str, message: str, code: str = "invalid") -> None:
        self.findings.append({"path": path, "message": message, "code": code})

    def text(self, value: Any, path: str, *, required: bool, max_chars: int = MAX_FIELD_CHARS) -> str | None:
        if value is None:
            if required:
                self.add(path, "is required", "required")
            return None
        if not isinstance(value, str):
            self.add(path, "must be a string")
            return None
        stripped = value.strip()
        if required and not stripped:
            self.add(path, "must not be empty", "required")
            return None
        if len(value) > max_chars:
            self.add(path, f"is longer than {max_chars} characters", "too_long")
        if DYNAMIC_CONTEXT_RE.search(value):
            self.add(
                path,
                "must not contain command syntax ('!' followed by a backtick, or a line starting with '!')",
                "executable",
            )
        return stripped

    def unknown(self, value: dict, allowed: set[str], path: str) -> None:
        for key in sorted(set(value) - allowed):
            self.add(f"{path}/{key}" if path else key, "is not a known field", "unknown_field")

    def object(self, value: Any, path: str, *, required: bool) -> dict | None:
        if value is None:
            if required:
                self.add(path, "is required", "required")
            return None
        if not isinstance(value, dict):
            self.add(path, "must be an object")
            return None
        return value

    def array(self, value: Any, path: str, *, required: bool, max_items: int, min_items: int = 0) -> list | None:
        if value is None:
            if required:
                self.add(path, "is required", "required")
            return None
        if not isinstance(value, list):
            self.add(path, "must be a list")
            return None
        if len(value) < min_items:
            self.add(path, f"needs at least {min_items} item(s)", "required")
        if len(value) > max_items:
            self.add(path, f"has more than {max_items} items", "too_many")
        return value

    def max_words(self, value: Any, path: str) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_WORDS_LIMIT:
            self.add(path, f"must be an integer from 1 to {MAX_WORDS_LIMIT}")
            return None
        return value


def canonical_json(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def payload_digest(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def selection_description(title: str, description: str, *, style: bool = False) -> str:
    noun = "writing style" if style else "content system"
    prefix = f"{SELECTION_PREFIX}{title} {noun} for an artifact."
    rest = description.strip()
    if rest.startswith(SELECTION_PREFIX):
        return rest
    return f"{prefix} {rest}".strip()


def content_kind(payload: dict) -> Literal["structure", "style"]:
    return "style" if payload.get("kind") == STYLE_KIND else "structure"


def validate_payload(raw: Any) -> dict:
    if isinstance(raw, dict) and "kind" in raw:
        if raw["kind"] != STYLE_KIND:
            raise PayloadError([{"path": "kind", "message": f"must be '{STYLE_KIND}' when present", "code": "invalid"}])
        return _validate_style(raw)
    return _validate_structure(raw)


def _integer_in_range(c: _Collector, value: Any, path: str, low: int, high: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        c.add(path, f"must be an integer from {low} to {high}")
        return None
    return value


def _validate_style(raw: dict) -> dict:
    c = _Collector()
    c.unknown(raw, _STYLE_TOP_KEYS, "")
    if raw.get("schema") != SCHEMA_VERSION:
        c.add("schema", f"must be {SCHEMA_VERSION}")
    out: dict[str, Any] = {"schema": SCHEMA_VERSION, "kind": STYLE_KIND}

    skill = c.object(raw.get("skill"), "skill", required=True)
    if skill is not None:
        c.unknown(skill, _SKILL_KEYS, "skill")
        name = c.text(skill.get("name"), "skill/name", required=True, max_chars=64)
        if name is not None and not SKILL_NAME_RE.match(name):
            c.add("skill/name", "must be lower-case letters, digits and dashes")
        title = c.text(skill.get("title"), "skill/title", required=True, max_chars=80)
        description = c.text(
            skill.get("description"), "skill/description", required=True, max_chars=MAX_SKILL_DESCRIPTION_CHARS
        )
        out["skill"] = {"name": name, "title": title, "description": description}

    out["purpose"] = c.text(raw.get("purpose"), "purpose", required=True)
    for key in ("when_to_use", "when_not_to_use"):
        value = c.text(raw.get(key), key, required=False)
        if value:
            out[key] = value

    languages = c.array(raw.get("languages"), "languages", required=True, max_items=20, min_items=1)
    if languages is not None:
        cleaned_languages: list[str] = []
        for i, code in enumerate(languages):
            if not isinstance(code, str) or not LANGUAGE_RE.match(code):
                c.add(f"languages/{i}", "must be an ISO 639-1 code such as 'en'")
            elif code in cleaned_languages:
                c.add(f"languages/{i}", "is not unique")
            else:
                cleaned_languages.append(code)
        out["languages"] = cleaned_languages

    sentence = c.object(raw.get("sentence"), "sentence", required=False)
    if sentence is not None:
        c.unknown(sentence, _SENTENCE_KEYS, "sentence")
        sentence_out: dict[str, int] = {}
        for key in sorted(_SENTENCE_KEYS):
            limit = _integer_in_range(
                c, sentence.get(key), f"sentence/{key}", MIN_SENTENCE_WORDS_LIMIT, MAX_SENTENCE_WORDS_LIMIT
            )
            if limit is not None:
                sentence_out[key] = limit
        if sentence_out:
            out["sentence"] = sentence_out

    paragraph = c.object(raw.get("paragraph"), "paragraph", required=False)
    if paragraph is not None:
        c.unknown(paragraph, _PARAGRAPH_KEYS, "paragraph")
        limit = _integer_in_range(
            c, paragraph.get("max_sentences"), "paragraph/max_sentences", 1, MAX_PARAGRAPH_SENTENCES_LIMIT
        )
        if limit is not None:
            out["paragraph"] = {"max_sentences": limit}

    avoid = c.array(raw.get("avoid"), "avoid", required=False, max_items=MAX_AVOID_ENTRIES)
    if avoid:
        avoid_out = []
        for i, item in enumerate(avoid):
            path = f"avoid/{i}"
            entry = c.object(item, path, required=True)
            if entry is None:
                continue
            c.unknown(entry, _AVOID_KEYS, path)
            text = c.text(entry.get("text"), f"{path}/text", required=True, max_chars=AVOID_TEXT_MAX_CHARS)
            use = c.text(entry.get("use"), f"{path}/use", required=False, max_chars=AVOID_TEXT_MAX_CHARS)
            row = {"text": text}
            if use:
                row["use"] = use
            avoid_out.append(row)
        out["avoid"] = avoid_out

    advisory = c.array(raw.get("advisory"), "advisory", required=False, max_items=len(ADVISORY_CHECKS))
    if advisory:
        for i, name in enumerate(advisory):
            if name not in ADVISORY_CHECKS:
                c.add(f"advisory/{i}", f"must be one of {', '.join(ADVISORY_CHECKS)}")
        if len(set(map(str, advisory))) != len(advisory):
            c.add("advisory", "must not repeat a check")
        out["advisory"] = list(advisory)

    rules = c.array(raw.get("rules"), "rules", required=True, max_items=MAX_STYLE_RULES, min_items=1)
    out["rules"] = [c.text(r, f"rules/{i}", required=True, max_chars=300) for i, r in enumerate(rules or [])]

    examples = c.array(raw.get("examples"), "examples", required=False, max_items=MAX_STYLE_EXAMPLES)
    if examples:
        examples_out = []
        for i, item in enumerate(examples):
            path = f"examples/{i}"
            pair = c.object(item, path, required=True)
            if pair is None:
                continue
            c.unknown(pair, _EXAMPLE_KEYS, path)
            examples_out.append(
                {
                    "before": c.text(pair.get("before"), f"{path}/before", required=True, max_chars=400),
                    "after": c.text(pair.get("after"), f"{path}/after", required=True, max_chars=400),
                }
            )
        out["examples"] = examples_out

    checklist = c.array(raw.get("checklist"), "checklist", required=True, max_items=MAX_CHECKLIST_ITEMS, min_items=1)
    out["checklist"] = [
        c.text(item, f"checklist/{i}", required=True, max_chars=300) for i, item in enumerate(checklist or [])
    ]

    if not c.findings and len(canonical_json(out)) > MAX_PAYLOAD_BYTES:
        c.add("", f"the payload is larger than {MAX_PAYLOAD_BYTES} bytes", "too_large")
    if c.findings:
        raise PayloadError(c.findings)
    return out


def _validate_structure(raw: Any) -> dict:
    c = _Collector()
    if not isinstance(raw, dict):
        raise PayloadError([{"path": "", "message": "must be a JSON object", "code": "invalid"}])
    c.unknown(raw, _TOP_KEYS, "")
    if raw.get("schema") != SCHEMA_VERSION:
        c.add("schema", f"must be {SCHEMA_VERSION}")
    out: dict[str, Any] = {"schema": SCHEMA_VERSION}

    skill = c.object(raw.get("skill"), "skill", required=True)
    if skill is not None:
        c.unknown(skill, _SKILL_KEYS, "skill")
        name = c.text(skill.get("name"), "skill/name", required=True, max_chars=64)
        if name is not None and not SKILL_NAME_RE.match(name):
            c.add("skill/name", "must be lower-case letters, digits and dashes")
        title = c.text(skill.get("title"), "skill/title", required=True, max_chars=80)
        description = c.text(
            skill.get("description"), "skill/description", required=True, max_chars=MAX_SKILL_DESCRIPTION_CHARS
        )
        out["skill"] = {"name": name, "title": title, "description": description}

    out["purpose"] = c.text(raw.get("purpose"), "purpose", required=True)
    for key in ("when_to_use", "when_not_to_use", "hierarchy", "visuals"):
        value = c.text(raw.get(key), key, required=False)
        if value:
            out[key] = value

    method = c.array(raw.get("method"), "method", required=False, max_items=MAX_METHOD_STEPS)
    if method:
        steps = []
        for i, item in enumerate(method):
            path = f"method/{i}"
            step = c.object(item, path, required=True)
            if step is None:
                continue
            c.unknown(step, _METHOD_KEYS, path)
            steps.append(
                {
                    "step": c.text(step.get("step"), f"{path}/step", required=True, max_chars=120),
                    "instruction": c.text(step.get("instruction"), f"{path}/instruction", required=True),
                }
            )
        out["method"] = steps

    lead = c.object(raw.get("lead"), "lead", required=False)
    if lead is not None:
        c.unknown(lead, _LEAD_KEYS, "lead")
        lead_out: dict[str, Any] = {}
        guidance = c.text(lead.get("guidance"), "lead/guidance", required=False)
        if guidance:
            lead_out["guidance"] = guidance
        words = c.max_words(lead.get("max_words"), "lead/max_words")
        if words is not None:
            lead_out["max_words"] = words
        if lead_out:
            out["lead"] = lead_out

    variants_raw = c.array(raw.get("variants"), "variants", required=False, max_items=MAX_VARIANTS)
    variant_ids: list[str] = []
    variants_out: list[dict[str, Any]] = []
    if variants_raw:
        for i, item in enumerate(variants_raw):
            path = f"variants/{i}"
            variant = c.object(item, path, required=True)
            if variant is None:
                continue
            c.unknown(variant, _VARIANT_KEYS, path)
            vid = c.text(variant.get("id"), f"{path}/id", required=True, max_chars=40)
            if vid is not None:
                if not SLUG_RE.match(vid):
                    c.add(f"{path}/id", "must be a slug (lower-case letters, digits, dashes)")
                elif vid in variant_ids:
                    c.add(f"{path}/id", "is not unique")
                variant_ids.append(vid)
            adds = c.array(variant.get("adds"), f"{path}/adds", required=True, max_items=MAX_SECTIONS, min_items=1)
            variants_out.append(
                {
                    "id": vid,
                    "title": c.text(variant.get("title"), f"{path}/title", required=True, max_chars=80),
                    "when": c.text(variant.get("when"), f"{path}/when", required=True),
                    "adds": [a for a in (adds or []) if isinstance(a, str)],
                }
            )

    sections = c.array(raw.get("sections"), "sections", required=True, max_items=MAX_SECTIONS, min_items=1)
    section_ids: list[str] = []
    sections_out: list[dict[str, Any]] = []
    for i, item in enumerate(sections or []):
        path = f"sections/{i}"
        section = c.object(item, path, required=True)
        if section is None:
            continue
        c.unknown(section, _SECTION_KEYS, path)
        sid = c.text(section.get("id"), f"{path}/id", required=True, max_chars=40)
        if sid is not None:
            if not SLUG_RE.match(sid):
                c.add(f"{path}/id", "must be a slug (lower-case letters, digits, dashes)")
            elif sid in section_ids:
                c.add(f"{path}/id", "is not unique")
            section_ids.append(sid)
        presence = section.get("presence", "required")
        if presence not in PRESENCE_VALUES:
            c.add(f"{path}/presence", f"must be one of {', '.join(PRESENCE_VALUES)}")
        entry: dict[str, Any] = {
            "id": sid,
            "title": c.text(section.get("title"), f"{path}/title", required=True, max_chars=80),
            "answers": c.text(section.get("answers"), f"{path}/answers", required=True, max_chars=300),
            "presence": presence,
        }
        words = c.max_words(section.get("max_words"), f"{path}/max_words")
        if words is not None:
            entry["max_words"] = words
        guidance = c.text(section.get("guidance"), f"{path}/guidance", required=False)
        if guidance:
            entry["guidance"] = guidance
        variant = section.get("variant")
        if variant is not None:
            if variant not in variant_ids:
                c.add(f"{path}/variant", "names no declared variant")
            entry["variant"] = variant
        sections_out.append(entry)
    out["sections"] = sections_out
    for i, variant in enumerate(variants_out):
        for added in variant["adds"]:
            owner = next((s for s in sections_out if s["id"] == added), None)
            if owner is None or owner.get("variant") != variant["id"]:
                c.add(f"variants/{i}/adds", f"'{added}' must be a section declared with variant '{variant['id']}'")
    if variants_out:
        out["variants"] = variants_out

    voice = c.object(raw.get("voice"), "voice", required=False)
    if voice is not None:
        c.unknown(voice, _VOICE_KEYS, "voice")
        voice_out: dict[str, Any] = {}
        rules = c.array(voice.get("rules"), "voice/rules", required=False, max_items=MAX_VOICE_RULES)
        if rules:
            voice_out["rules"] = [
                c.text(r, f"voice/rules/{i}", required=True, max_chars=300) for i, r in enumerate(rules)
            ]
        phrases = c.array(
            voice.get("banned_phrases"), "voice/banned_phrases", required=False, max_items=MAX_BANNED_PHRASES
        )
        if phrases:
            cleaned = []
            for i, phrase in enumerate(phrases):
                text = c.text(phrase, f"voice/banned_phrases/{i}", required=True, max_chars=BANNED_PHRASE_MAX_CHARS)
                if text is not None and len(text) < BANNED_PHRASE_MIN_CHARS:
                    c.add(f"voice/banned_phrases/{i}", f"must be at least {BANNED_PHRASE_MIN_CHARS} characters")
                cleaned.append(text)
            voice_out["banned_phrases"] = cleaned
        if voice_out:
            out["voice"] = voice_out

    checklist = c.array(raw.get("checklist"), "checklist", required=True, max_items=MAX_CHECKLIST_ITEMS, min_items=1)
    out["checklist"] = [
        c.text(item, f"checklist/{i}", required=True, max_chars=300) for i, item in enumerate(checklist or [])
    ]

    if not c.findings and len(canonical_json(out)) > MAX_PAYLOAD_BYTES:
        c.add("", f"the payload is larger than {MAX_PAYLOAD_BYTES} bytes", "too_large")
    if c.findings:
        raise PayloadError(c.findings)
    return out
