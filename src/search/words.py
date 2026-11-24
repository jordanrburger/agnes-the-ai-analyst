from __future__ import annotations

import re

_WORD = re.compile(
    r"[^\W_\u00b2\u00b3\u00b9\u00bc-\u00be\u2070\u2074-\u2079\u2080-\u2089\u2150-\u215f\u2189\u2460-\u24ff\u2776-\u2793]+"
)


def words(text: str | None) -> list[str]:
    return _WORD.findall((text or "").lower())
