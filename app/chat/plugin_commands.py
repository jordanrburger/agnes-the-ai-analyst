from __future__ import annotations

import re
import shlex

import duckdb

from app.chat.marketplace_payload import PLUGIN_ROOT_TOKEN, plugin_root_path
from app.chat.skills_catalog import DELIVERY_SKILLS, marketplace_command_winners
from src.marketplace_filter import resolve_user_marketplace
from src.store_guardrails._frontmatter import match_frontmatter

_INVOCATION = re.compile(r"/([^\s/]+)(?:\s+(.*))?", re.DOTALL)

_PLACEHOLDER = re.compile(r"\$ARGUMENTS\[(\d+)\]|\$ARGUMENTS|\$(\d+)")


def split_typed_text(text: str) -> tuple[str, str]:
    from app.chat import day_context, reply_context, run_context, working_copy
    from app.chat.artifact_attachments import split_attached
    from app.chat.artifact_selection import split_grounded

    typed = text
    while True:
        for split in (
            split_attached,
            working_copy.split,
            day_context.split,
            run_context.split,
            split_grounded,
            reply_context.split,
        ):
            parsed = split(typed)
            if parsed is not None:
                typed = parsed[1]
                break
        else:
            return text[: len(text) - len(typed)], typed


def parse_invocation(text: str) -> tuple[str, str] | None:
    match = _INVOCATION.fullmatch(text.strip())
    if match is None:
        return None
    return match.group(1), (match.group(2) or "").strip()


def expand_arguments(template: str, arguments: str) -> str:
    try:
        positional = shlex.split(arguments)
    except ValueError:
        positional = [arguments]

    def substitute(match: re.Match[str]) -> str:
        index = match.group(1) or match.group(2)
        if index is None:
            return arguments
        position = int(index)
        return positional[position] if position < len(positional) else match.group(0)

    expanded = _PLACEHOLDER.sub(substitute, template)
    if expanded == template and arguments:
        return f"{template}\n\nARGUMENTS: {arguments}"
    return expanded


def plugin_command_prompt(conn: duckdb.DuckDBPyConnection | None, user: object, text: str) -> str | None:
    prefix, typed = split_typed_text(text)
    invocation = parse_invocation(typed)
    if invocation is None:
        return None
    token, arguments = invocation
    for entry in marketplace_command_winners(resolve_user_marketplace(conn, user), delivery=DELIVERY_SKILLS):
        if entry["name"] != token:
            continue
        source = entry["command_md"].read_text(encoding="utf-8", errors="replace")
        span = match_frontmatter(source)
        body = (source[span[2] :] if span else source).lstrip("\r\n")
        return prefix + expand_arguments(body.replace(PLUGIN_ROOT_TOKEN, plugin_root_path(entry["plugin"])), arguments)
    return None
