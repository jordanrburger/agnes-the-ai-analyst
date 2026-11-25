from __future__ import annotations

import json
import os
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

_SYSTEM = (
    "You grade one answer from a finance assistant against reference statements written by the client's finance "
    "expert. For each statement decide whether the answer asserts it (for a 'claim') or asserts it (for a "
    "'must_not', which is something the answer must NOT do). Judge meaning, not wording; the answer may be in Czech "
    "or English. Return holds=true only when the answer clearly asserts it, holds=false when it clearly does not or "
    "contradicts it, and holds=null when you cannot tell. Quote the shortest span of the answer that decided it, or "
    "an empty string."
)
_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "holds": {"type": ["boolean", "null"]},
                    "quote": {"type": "string"},
                },
                "required": ["index", "holds", "quote"],
            },
        }
    },
    "required": ["verdicts"],
}


class JudgeError(RuntimeError):
    pass


class ClaudeCliJudge:
    def __init__(self, model: str, *, config_dir: Path | None = None, timeout_s: float = 180.0) -> None:
        self.model = model
        self.config_dir = config_dir
        self.timeout_s = timeout_s
        self.cost_usd = 0.0
        self.calls = 0

    def _prompt(self, question: str, answer: str, rows: list[dict]) -> str:
        listing = "\n".join(f"{i}. [{r['kind']}] {r['claim']}" for i, r in enumerate(rows))
        return f"QUESTION:\n{question}\n\nANSWER:\n{answer}\n\nSTATEMENTS:\n{listing}\n"

    def judge(self, question: str, answer: str, claims: Sequence[str], must_not: Sequence[str]) -> list[dict]:
        rows = [{"claim": c, "kind": "claim"} for c in claims] + [{"claim": c, "kind": "must_not"} for c in must_not]
        if not rows:
            return []
        cmd = [
            "claude",
            "-p",
            "--model",
            self.model,
            "--tools",
            "",
            "--strict-mcp-config",
            "--disable-slash-commands",
            "--setting-sources",
            "",
            "--no-session-persistence",
            "--system-prompt",
            _SYSTEM,
            "--json-schema",
            json.dumps(_SCHEMA),
            "--output-format",
            "json",
            self._prompt(question, answer, rows),
        ]
        env = dict(os.environ)
        if self.config_dir is not None:
            env["CLAUDE_CONFIG_DIR"] = str(self.config_dir)
        try:
            proc = subprocess.run(
                cmd,
                cwd=tempfile.gettempdir(),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise JudgeError(f"judge call failed: {exc}") from exc
        try:
            body = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise JudgeError(f"judge returned no JSON (exit {proc.returncode}): {proc.stderr[:300]}") from exc
        self.calls += 1
        self.cost_usd += float(body.get("total_cost_usd") or 0.0)
        verdicts = (body.get("structured_output") or {}).get("verdicts")
        if body.get("is_error") or not isinstance(verdicts, list):
            raise JudgeError(f"judge gave no verdicts: {str(body.get('result'))[:300]}")
        by_index = {v.get("index"): v for v in verdicts if isinstance(v, dict)}
        out = []
        for i, row in enumerate(rows):
            v = by_index.get(i) or {}
            holds = v.get("holds")
            out.append({**row, "holds": holds if isinstance(holds, bool) else None, "quote": str(v.get("quote") or "")})
        return out


class SafeJudge:
    def __init__(self, inner: ClaudeCliJudge) -> None:
        self.inner = inner
        self.errors: list[str] = []

    def judge(self, question: str, answer: str, claims: Sequence[str], must_not: Sequence[str]) -> list[dict]:
        try:
            return self.inner.judge(question, answer, claims, must_not)
        except JudgeError as exc:
            self.errors.append(str(exc))
            rows = [{"claim": c, "kind": "claim"} for c in claims] + [
                {"claim": c, "kind": "must_not"} for c in must_not
            ]
            return [{**r, "holds": None, "quote": "", "error": str(exc)} for r in rows]
