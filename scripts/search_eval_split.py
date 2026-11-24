#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

SALT = "teag-2395-held-out-v1"
DEFAULT_PERCENT = 30


def held_out(document: str, percent: int, salt: str = SALT) -> bool:
    digest = hashlib.sha256(f"{salt}:{document}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % 100 < percent


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def split(questions: list[dict], document_key: str, percent: int) -> tuple[list[dict], list[dict]]:
    tuned: list[dict] = []
    kept_out: list[dict] = []
    for question in questions:
        (kept_out if held_out(str(question[document_key]), percent) else tuned).append(question)
    return tuned, kept_out


def documents(items: list[dict], document_key: str) -> set[str]:
    return {str(item[document_key]) for item in items}


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def run_split(args: argparse.Namespace) -> int:
    tuned_path, held_path, manifest_path = (
        args.out / name for name in ("tuned.json", "held-out.json", "manifest.json")
    )
    if args.questions.resolve() in {path.resolve() for path in (tuned_path, held_path, manifest_path)}:
        print("the questions file is one of the files this command writes; use another --out", file=sys.stderr)
        return 2
    source_sha256 = file_sha256(args.questions)
    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    tuned, kept_out = split(questions, args.document_key, args.percent)
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(tuned_path, tuned)
    write_json(held_path, kept_out)
    write_json(
        manifest_path,
        {
            "source": args.questions.name,
            "source_sha256": source_sha256,
            "salt": SALT,
            "held_out_percent": args.percent,
            "document_key": args.document_key,
            "tuned": {
                "questions": len(tuned),
                "documents": len(documents(tuned, args.document_key)),
                "sha256": file_sha256(tuned_path),
            },
            "held_out": {
                "questions": len(kept_out),
                "documents": len(documents(kept_out, args.document_key)),
                "sha256": file_sha256(held_path),
            },
        },
    )
    print(f"tuned {len(tuned)} questions, held out {len(kept_out)}; manifest {manifest_path}")
    return 0


def run_verify(args: argparse.Namespace) -> int:
    manifest = json.loads((args.out / "manifest.json").read_text(encoding="utf-8"))
    problems = []
    for name, key in (("tuned.json", "tuned"), ("held-out.json", "held_out")):
        if file_sha256(args.out / name) != manifest[key]["sha256"]:
            problems.append(f"{name} differs from the manifest")
    held = json.loads((args.out / "held-out.json").read_text(encoding="utf-8"))
    tuned = json.loads((args.out / "tuned.json").read_text(encoding="utf-8"))
    document_key = manifest["document_key"]
    if documents(held, document_key) & documents(tuned, document_key):
        problems.append("a document is on both sides of the split")
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("the split is intact")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Split search evaluation questions by document into tuned and held-out."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("split", help="write tuned.json, held-out.json and manifest.json")
    make.add_argument("questions", type=Path, help="a JSON list of questions")
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--document-key", default="doc", help="the field that names the document of a question")
    make.add_argument("--percent", type=int, default=DEFAULT_PERCENT, help="share of documents held out, 1 to 99")
    make.set_defaults(run=run_split)
    check = commands.add_parser("verify", help="check the files in --out against their manifest")
    check.add_argument("--out", type=Path, required=True)
    check.set_defaults(run=run_verify)
    args = parser.parse_args(argv)
    if args.command == "split" and not 1 <= args.percent <= 99:
        parser.error("--percent must be between 1 and 99")
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
