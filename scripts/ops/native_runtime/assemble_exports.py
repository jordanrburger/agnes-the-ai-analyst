from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from migrate_workspaces import atomic_json, sha256, validate_exports
from workspace_export import verify_archive


def assemble(candidates, root, capture_id, instance):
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
            }
        )
    result = {
        "format": 1,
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
    args = parser.parse_args()
    if (args.exports / "index.json").exists():
        raise ValueError("A sealed export manifest cannot be overwritten")
    result = assemble(json.loads(args.inventory.read_text()), args.exports, args.capture_id, args.instance)
    atomic_json(args.exports / "index.json", result)
    print(json.dumps({"sealed": True, "conversations": len(result["sessions"])}))


if __name__ == "__main__":
    main()
