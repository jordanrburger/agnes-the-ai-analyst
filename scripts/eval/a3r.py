from __future__ import annotations

import hashlib
from pathlib import Path

from scripts.eval.arms import AnthropicArm, ArmExecutor, _now_iso
from scripts.eval.prompts import Prompt
from scripts.eval.records import RunRecord, TokenCounts, read_record, record_path

SOURCE_ARM = "A4"


def evidence_block(result: dict) -> str:
    failed = ' error="true"' if result.get("is_error") else ""
    return f'<evidence tool="{result["tool"]}"{failed}>\n{result["content"]}\n</evidence>'


def build_context(seed_pack: str, record: RunRecord) -> str:
    results = (record.raw or {}).get("tool_results")
    if results is None:
        raise ValueError(f"{record.prompt_id} run {record.run_index} has no tool_results; rerun A4 with result capture")
    blocks = [f"<seed_pack>\n{seed_pack}\n</seed_pack>"]
    blocks += [evidence_block(r) for r in results]
    return "\n\n".join(blocks)


class A3rArm(ArmExecutor):
    arm = "A3r"

    def __init__(
        self,
        *,
        runs_dir: Path,
        seed_pack_file: Path,
        model: str,
        api_key_env: str = "ANTHROPIC_API_KEY",
        max_tokens: int = 4096,
    ) -> None:
        self.runs_dir = runs_dir
        self.seed_pack = seed_pack_file.read_bytes().decode("utf-8")
        self.model = model
        self.api_key_env = api_key_env
        self.max_tokens = max_tokens

    def run(self, prompt: Prompt, *, persona: str | None, run_index: int, round_id: str) -> RunRecord:
        source = record_path(self.runs_dir, round_id, SOURCE_ARM, prompt.id, run_index, persona)
        from_record = source.relative_to(self.runs_dir).with_suffix("").as_posix()
        try:
            a4 = read_record(source)
            if a4.errors:
                raise ValueError(f"{from_record} failed ({'; '.join(a4.errors)}), so there is no evidence to replay")
            context = build_context(self.seed_pack, a4)
        except (OSError, ValueError) as exc:
            return self._refused(
                prompt,
                persona=persona,
                run_index=run_index,
                round_id=round_id,
                reason=str(exc),
                from_record=from_record,
            )
        inner = AnthropicArm(
            arm=self.arm,
            model=self.model,
            api_key_env=self.api_key_env,
            max_tokens=self.max_tokens,
            system=context,
            cache_system=False,
        )
        record = inner.run(prompt, persona=persona, run_index=run_index, round_id=round_id)
        record.raw = (record.raw or {}) | {
            "from_record": from_record,
            "context_sha256": hashlib.sha256(context.encode("utf-8")).hexdigest(),
            "evidence_count": len((a4.raw or {}).get("tool_results") or []),
        }
        return record

    def _refused(
        self, prompt: Prompt, *, persona: str | None, run_index: int, round_id: str, reason: str, from_record: str
    ) -> RunRecord:
        now = _now_iso()
        return RunRecord(
            round=round_id,
            arm=self.arm,
            prompt_id=prompt.id,
            run_index=run_index,
            persona=persona,
            source="api",
            transcript=[],
            started_at=now,
            completed_at=now,
            tokens=TokenCounts(),
            turns=0,
            errors=[reason],
            raw={"from_record": from_record},
        )
