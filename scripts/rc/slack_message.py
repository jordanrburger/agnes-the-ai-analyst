#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_FAILED = 1
SECTION_LIMIT = 3000
BLOCK_LIMIT = 50
FIELD_LIMIT = 2000
FIELD_COUNT_LIMIT = 10
ALERT_EMOJI = "⚠️"
HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")


class SlackError(Exception):
    pass


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def link(url: str, label: str) -> str:
    if not url:
        return escape(label)
    return f"<{url.replace('>', '%3E').replace('|', '%7C')}|{escape(label).replace('|', '/')}>"


def hex_colour(value: str) -> str:
    if not HEX_COLOUR.fullmatch(value):
        raise ValueError(f"{value!r} is not a #RRGGBB colour")
    return value


def field(label: str, value: str) -> str:
    return f"*{escape(label)}*\n{value}"


def _fit(text: str, limit: int = SECTION_LIMIT) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def message(
    fallback: str, sections: Sequence[str], *, colour: str | None, fields: Sequence[str] = ()
) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = []
    shown = [{"type": "mrkdwn", "text": _fit(text, FIELD_LIMIT)} for text in fields if text][:FIELD_COUNT_LIMIT]
    if shown:
        blocks.append({"type": "section", "fields": shown})
    blocks += [{"type": "section", "text": {"type": "mrkdwn", "text": _fit(text)}} for text in sections if text]
    attachment: dict[str, Any] = {"fallback": fallback, "blocks": blocks[:BLOCK_LIMIT]}
    if colour is not None:
        attachment["color"] = hex_colour(colour)
    return {"text": fallback, "attachments": [attachment]}


Opener = Callable[[urllib.request.Request, float], Any]


def _open(request: urllib.request.Request, timeout_s: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout_s)


def post(webhook_url: str, payload: dict[str, Any], timeout_s: float, opener: Opener = _open) -> None:
    if not webhook_url.startswith("https://"):
        raise SlackError("the webhook URL must be an https:// URL")
    request = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener(request, timeout_s) as response:
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        raise SlackError(f"Slack answered {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SlackError(f"Slack could not be reached ({type(exc).__name__})") from None
    if not 200 <= status < 300:
        raise SlackError(f"Slack answered {status}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="POST a JSON payload file to a Slack incoming webhook.")
    parser.add_argument("--payload", required=True, type=Path, help="the JSON message")
    parser.add_argument("--webhook-env", required=True, help="the environment variable that holds the webhook URL")
    parser.add_argument("--timeout-s", required=True, type=float, help="seconds for the request")
    args = parser.parse_args(argv)
    webhook = os.environ.get(args.webhook_env, "").strip()
    if not webhook:
        print(f"::error::{args.webhook_env} is not set; the Slack message was not sent")
        return EXIT_FAILED
    try:
        payload = json.loads(args.payload.read_text(encoding="utf-8"))
        post(webhook, payload, args.timeout_s)
    except (OSError, ValueError) as exc:
        print(f"::error::the Slack payload {args.payload} is unreadable ({type(exc).__name__})")
        return EXIT_FAILED
    except SlackError as exc:
        print(f"::error::{exc}; the Slack message was not sent")
        return EXIT_FAILED
    print("sent to Slack")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
