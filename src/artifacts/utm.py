"""UTM labels on a public artifact link.

A label is what the link says about its channel, never who holds it: anyone
can edit it and a forwarded link carries the same one. Parsing is lenient, as
the query is untrusted and a bad value only loses its label. Building is
strict, as the author should hear about a value the reader side would drop.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

UTM_PARAMS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content")
MAX_UTM_CHARS = 100
MAX_UTM_JSON_CHARS = 2000


def valid_utm_value(value: str) -> bool:
    if not value or len(value) > MAX_UTM_CHARS:
        return False
    return not any(unicodedata.category(char) in ("Cc", "Cs", "Cf", "Zl", "Zp") for char in value)


def parse_utm(query_params: Any) -> dict[str, str]:
    """The labels of one request; the first occurrence of a parameter wins.

    ``MAX_UTM_JSON_CHARS`` keeps the signed token inside the 4 KB report limit
    even when every value is at full length in a script that JSON escapes.
    """
    labels: dict[str, str] = {}
    spent = 0
    for name in UTM_PARAMS:
        values = query_params.getlist(name)
        if not values or not valid_utm_value(values[0]):
            continue
        spent += len(json.dumps(values[0]))
        if spent > MAX_UTM_JSON_CHARS:
            break
        labels[name] = values[0]
    return labels


class _ParsedQuery:
    def __init__(self, query: str) -> None:
        self._values = parse_qs(query, keep_blank_values=True)

    def getlist(self, name: str) -> list[str]:
        return self._values.get(name, [])


def utm_query(labels: Mapping[str, str]) -> str:
    return urlencode([(name, labels[name]) for name in UTM_PARAMS if labels.get(name)])


def build_utm_link(url: str, labels: Mapping[str, str | None]) -> str:
    """``url`` with ``labels`` as its only UTM parameters; ``ValueError`` on a
    value or a set of values the reader would drop, or an empty label set."""
    chosen = {name: labels[name] for name in UTM_PARAMS if labels.get(name)}
    if not chosen:
        raise ValueError("give at least one of source, medium, campaign, term or content")
    for name, value in chosen.items():
        if not valid_utm_value(str(value)):
            raise ValueError(f"{name} must be at most {MAX_UTM_CHARS} characters with no control characters")
    parts = urlsplit(url)
    kept = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key not in UTM_PARAMS]
    query = urlencode(kept + [(name, chosen[name]) for name in UTM_PARAMS if name in chosen])
    survived = parse_utm(_ParsedQuery(query))
    lost = [name for name, value in chosen.items() if survived.get(name) != value]
    if lost:
        raise ValueError(f"the link would lose {', '.join(lost)}: the labels are too long together; shorten them")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
