"""`docs/clients.md`'s capability table must match `src/clients.py::CLIENTS`."""

from __future__ import annotations

from pathlib import Path

from src.clients import CAPABILITIES, CLIENTS

DOC = Path(__file__).resolve().parent.parent / "docs" / "clients.md"


def _table_rows() -> list[list[str]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = lines.index("## Capability table")
    rows: list[list[str]] = []
    in_table = False
    for line in lines[start + 1 :]:
        if line.startswith("|"):
            in_table = True
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif in_table:
            break
    return rows


def test_header_lists_every_capability_in_order():
    header = _table_rows()[0]
    assert header[:3] == ["Client", "Id", "Surfaces"]
    assert header[3:] == list(CAPABILITIES)


def test_one_row_per_client_matching_the_definition():
    body = _table_rows()[2:]
    assert [r[1].strip("`") for r in body] == [c.id for c in CLIENTS]
    for row, definition in zip(body, CLIENTS, strict=True):
        assert row[0] == definition.label
        assert [s.strip() for s in row[2].split(",")] == list(definition.surfaces)
        assert row[3:] == [definition.capabilities[cap] for cap in CAPABILITIES]


def test_every_degraded_capability_is_explained_in_the_doc():
    text = DOC.read_text(encoding="utf-8")
    for definition in CLIENTS:
        for cap, state in definition.capabilities.items():
            if state != "supported":
                assert f"**{cap}**" in text, f"{definition.id}.{cap} is {state} but docs/clients.md does not explain it"
