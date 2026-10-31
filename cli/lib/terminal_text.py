import re
from typing import Any

from rich.text import Text

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _visible_escape(match: re.Match) -> str:
    return f"\\u{ord(match.group()):04x}"


def terminal_text(value: Any) -> Text:
    if value is None:
        return Text("")
    return Text(_CONTROL_CHARACTERS.sub(_visible_escape, str(value)))
