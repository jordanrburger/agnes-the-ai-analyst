from __future__ import annotations

from typing import Any

from src.artifacts import editor_assistant as core
from src.artifacts import editor_assistant_firewall as firewall
from src.artifacts.errors import InvalidContent, ProposalRejected

KINDS = ("move", "delete", "replace", "insert")
MAX_BLOCKS = 1000
MAX_OPERATIONS = 200
MAX_TOTAL_MARKDOWN_CHARS = core.MAX_PROPOSAL_CHARS
LABEL_EXCERPT_CHARS = 60

SHAPE = "the model did not answer in the expected shape"


def block_text(block: dict[str, Any]) -> str:
    if block.get("replaceable"):
        return str(block.get("markdown") or "")
    return str(block.get("label") or "")


def outline_size(blocks: list[dict[str, Any]]) -> int:
    return sum(len(block_text(block)) for block in blocks)


def _too_long() -> InvalidContent:
    error = InvalidContent(
        "This document is too long to read in one go. Select the part you want to change and ask again."
    )
    error.extra["reason"] = "document_too_long"
    return error


def check_blocks(blocks: list[dict[str, Any]], limit: int) -> None:
    if len(blocks) > MAX_BLOCKS:
        raise _too_long()
    for block in blocks:
        if block.get("replaceable") and block.get("markdown") is None:
            raise InvalidContent("a replaceable block needs its Markdown")
        if not block.get("replaceable") and block.get("label") is None:
            raise InvalidContent("a block that cannot be replaced needs a label")
    if outline_size(blocks) > limit:
        raise _too_long()


def document_text(blocks: list[dict[str, Any]]) -> str:
    return "\n\n".join(text for text in (block_text(block) for block in blocks) if text)


def render(blocks: list[dict[str, Any]]) -> str:
    parts = []
    for index, block in enumerate(blocks):
        kind = "".join(char for char in str(block.get("type") or "block")[:30] if char.isalnum() or char in "_-")
        replaceable = "yes" if block.get("replaceable") else "no"
        parts.append(
            f'<block index="{index}" type="{kind}" replaceable="{replaceable}">\n'
            f"{core._fence(block_text(block))}\n</block>"
        )
    return "\n".join(parts)


def _excerpt(block: dict[str, Any]) -> str:
    flat = " ".join(block_text(block).split())
    return flat if len(flat) <= LABEL_EXCERPT_CHARS else flat[:LABEL_EXCERPT_CHARS] + "..."


def _whole(value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProposalRejected("the model addressed a block with something that is not a whole number")
    if value < low or value > high:
        raise ProposalRejected("the model addressed a block that does not exist")
    return value


def validate(
    raw: Any,
    blocks: list[dict[str, Any]],
    *,
    known: set[str] | frozenset[str],
    person: str,
    slides: bool,
) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ProposalRejected(SHAPE)
    if not raw:
        raise ProposalRejected("the model did not return any change")
    if len(raw) > MAX_OPERATIONS:
        raise ProposalRejected(f"the edit has more than {MAX_OPERATIONS} changes")
    count = len(blocks)
    operations: list[dict[str, Any]] = []
    subjects: set[int] = set()
    gone: set[int] = set()
    total = 0
    for item in raw:
        if not isinstance(item, dict) or item.get("op") not in KINDS:
            raise ProposalRejected(SHAPE)
        kind = str(item["op"])
        block: int | None = None
        after: int | None = None
        markdown: str | None = None
        if kind != "insert":
            block = _whole(item.get("block"), 0, count - 1)
            if block in subjects:
                raise ProposalRejected("the edit changes the same block more than once")
            subjects.add(block)
        if kind in ("move", "insert"):
            after = _whole(item.get("after"), -1, count - 1)
        if kind == "move" and after == block:
            raise ProposalRejected("the edit moves a block after itself")
        if kind in ("move", "delete") and block is not None:
            gone.add(block)
        if kind in ("replace", "insert"):
            text = item.get("markdown")
            if not isinstance(text, str):
                raise ProposalRejected(SHAPE)
            markdown = text.replace("\r\n", "\n").strip("\n")
            if not markdown.strip():
                raise ProposalRejected("the edit contains an empty text; removing a block is a separate change")
            total += len(markdown)
            if total > MAX_TOTAL_MARKDOWN_CHARS:
                raise ProposalRejected(f"the edit writes more than {MAX_TOTAL_MARKDOWN_CHARS} characters")
        if kind == "replace" and block is not None and not blocks[block].get("replaceable"):
            raise ProposalRejected("the edit rewrites a block the editor cannot rewrite")
        operations.append({"kind": kind, "block": block, "after": after, "markdown": markdown})
    for operation in operations:
        if operation["after"] in gone:
            raise ProposalRejected("the edit places something after a block that is moved or deleted")
    for operation in operations:
        if operation["markdown"] is not None:
            original = blocks[operation["block"]] if operation["kind"] == "replace" else None
            operation["markdown"] = firewall.check_text(
                operation["markdown"],
                known=set(known),
                person=person,
                slides=slides,
                original_rules=firewall.top_level_rules(block_text(original)) if original else 0,
            )
    return operations


def labels(operations: list[dict[str, Any]], blocks: list[dict[str, Any]]) -> list[str]:
    def name(index: int | None) -> str:
        if index is None or index < 0:
            return "the top"
        return f"block {index + 1} ({_excerpt(blocks[index])})"

    lines = []
    for operation in operations:
        kind = operation["kind"]
        if kind == "move":
            lines.append(f"Move {name(operation['block'])} after {name(operation['after'])}")
        elif kind == "delete":
            lines.append(f"Delete {name(operation['block'])}")
        elif kind == "replace":
            lines.append(f"Change {name(operation['block'])}")
        else:
            lines.append(f"Add text after {name(operation['after'])}")
    return lines
