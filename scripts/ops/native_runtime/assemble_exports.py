from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from migrate_workspaces import atomic_json, sha256, validate_exports, validate_unavailable_source
from workspace_export import verify_archive


def assemble(candidates, root, capture_id, instance, *, unavailable_sources=None):
    approvals = {}
    expected = {row["chat_id"]: row for row in candidates}
    if unavailable_sources is not None and not isinstance(unavailable_sources, list):
        raise ValueError("Unavailable sources must be an explicit list of conversation acceptances")
    for approval in unavailable_sources or []:
        if not isinstance(approval, dict):
            raise TypeError("Invalid unavailable-source acceptance")
        chat_id = approval.get("chat_id")
        if not isinstance(chat_id, str) or chat_id not in expected or chat_id in approvals:
            raise ValueError("Unavailable-source acceptance must name one unique migration candidate")
        validate_unavailable_source(approval, expected[chat_id], instance, capture_id)
        approvals[chat_id] = approval
    rows = []
    for candidate in candidates:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", candidate["chat_id"]):
            raise ValueError("Invalid conversation identity")
        directory = root / candidate["chat_id"]
        if root.is_symlink() or directory.is_symlink():
            raise ValueError("Unsafe export directory")
        receipt = json.loads((directory / "source.json").read_text())
        manifest = json.loads((directory / "manifest.json").read_text())
        if any(receipt.get(key) != candidate[key] for key in ("chat_id", "engine_chat_id", "history_sha256")):
            raise ValueError("Export receipt belongs to a different conversation generation")
        if receipt.get("source_quiesced") is not True or manifest.get("source_quiesced") is not True:
            raise ValueError("Export source was not quiesced")
        if not receipt.get("recovery_reference"):
            raise ValueError("An independently retained recovery reference is required")
        archive = directory / "workspace.tar"
        if sha256(archive) != manifest["archive_sha256"]:
            raise ValueError("Export checksum differs")
        verify_archive(archive, manifest["entries"])
        rows.append(
            {
                **candidate,
                "archive": candidate["chat_id"] + "/workspace.tar",
                "archive_sha256": manifest["archive_sha256"],
                "recovery_reference": receipt["recovery_reference"],
                "source_kind": receipt.get("source_kind", "sandbox"),
                **(
                    {"unavailable_source": approvals[candidate["chat_id"]]} if candidate["chat_id"] in approvals else {}
                ),
            }
        )
    result = {
        "format": 2 if approvals else 1,
        "instance": instance,
        "capture_id": capture_id,
        "sessions": rows,
    }
    validate_exports(candidates, result, root, instance, capture_id)
    return result


def main():
    parser = argparse.ArgumentParser(description="Seal complete, quiesced workspace exports for one captured inventory")
    parser.add_argument("--instance", required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--exports", type=Path, required=True)
    parser.add_argument("--capture-id", required=True)
    parser.add_argument("--unavailable-sources", type=Path, help="Operator-approved missing-source dispositions")
    args = parser.parse_args()
    if (args.exports / "index.json").exists():
        raise ValueError("A sealed export manifest cannot be overwritten")
    result = assemble(
        json.loads(args.inventory.read_text()),
        args.exports,
        args.capture_id,
        args.instance,
        unavailable_sources=json.loads(args.unavailable_sources.read_text()) if args.unavailable_sources else None,
    )
    atomic_json(args.exports / "index.json", result)
    print(
        json.dumps(
            {
                "sealed": True,
                "conversations": len(result["sessions"]),
                "accepted_unavailable_sources": [
                    row["chat_id"] for row in result["sessions"] if "unavailable_source" in row
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
