from __future__ import annotations

from app import switches
from app.chat.cant_help import attach_cant_help

ANSWER = """Revenue by store isn't in Agnes yet.

```sources
assumption: no store table is registered | origin: data
cant_help: store-level revenue isn't in Agnes; only company totals are.
```
"""


def test_a_cant_help_line_reaches_the_sources_only_while_the_switch_is_on(monkeypatch):
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name != "quick_choices" and real(name))
    sources: dict = {}
    attach_cant_help(sources, ANSWER)
    assert "cant_help" not in sources
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "quick_choices" or real(name))
    attach_cant_help(sources, ANSWER)
    assert sources["cant_help"] == {"reason": "Store-level revenue isn't in Agnes; only company totals are."}
    plain: dict = {}
    attach_cant_help(plain, "No block here.")
    assert plain == {}
