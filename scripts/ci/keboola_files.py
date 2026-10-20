from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
from pathlib import Path

if __package__:
    from .test_results_upload import Storage, UploadError
else:
    from test_results_upload import Storage, UploadError  # type: ignore[no-redef]

PAGE_SIZE = 100
REFUSED_STATUSES = (400, 401, 403)


def tag_query(tags: list[str], limit: int, offset: int) -> str:
    fields = [("tags[]", tag) for tag in tags] + [("limit", str(limit)), ("offset", str(offset))]
    return urllib.parse.urlencode(fields)


def list_files(storage: Storage, tags: list[str]) -> list[dict]:
    files: list[dict] = []
    offset = 0
    while True:
        page = storage.request(
            "files list",
            f"{storage.base}/files?{tag_query(tags, PAGE_SIZE, offset)}",
            headers=storage.auth(),
        )
        if not isinstance(page, list) or not all(
            isinstance(item, dict) and isinstance(item.get("tags"), list) for item in page
        ):
            raise UploadError("files list: unexpected response, expected an array of files with tags")
        files.extend(item for item in page if set(tags) <= set(item["tags"]))
        if len(page) < PAGE_SIZE:
            return files
        offset += PAGE_SIZE


def duplicate_samples(files: list[dict], unique_tag_prefix: str) -> list[dict]:
    if not unique_tag_prefix:
        return []
    seen: set[str] = set()
    extras: list[dict] = []
    for item in sorted(files, key=lambda entry: int(entry["id"])):
        unique_tags = [tag for tag in item.get("tags", []) if tag.startswith(unique_tag_prefix)]
        if any(tag in seen for tag in unique_tags):
            extras.append(item)
        seen.update(unique_tags)
    return extras


def select_for_pruning(files: list[dict], keep: int, unique_tag_prefix: str = "") -> list[dict]:
    extras = duplicate_samples(files, unique_tag_prefix)
    extra_ids = {int(item["id"]) for item in extras}
    remaining = [item for item in files if int(item["id"]) not in extra_ids]
    newest_first = sorted(remaining, key=lambda item: int(item["id"]), reverse=True)
    return extras + newest_first[keep:]


def delete_file(storage: Storage, file_id: str) -> None:
    storage.request(
        "files delete",
        storage.path("files", file_id),
        headers=storage.auth(),
        method="DELETE",
    )


def upload(storage: Storage, path: Path, tags: list[str], permanent: bool, once_tag: str) -> int:
    if once_tag and list_files(storage, [once_tag]):
        print(f"Keboola files: skipped, a file tagged {once_tag} already exists")
        return 0
    all_tags = tuple(dict.fromkeys([*tags, *([once_tag] if once_tag else [])]))
    payload = path.read_bytes()
    stored_permanent = permanent
    try:
        file_id = storage.upload_file(payload, path.name, all_tags, permanent, "application/octet-stream")
    except UploadError as error:
        if not permanent or error.status not in REFUSED_STATUSES:
            raise
        print(f"::warning::Keboola files: permanent upload refused ({error}); storing without isPermanent")
        stored_permanent = False
        file_id = storage.upload_file(payload, path.name, all_tags, False, "application/octet-stream")
    print(f"Keboola files: uploaded {path.name} as file {file_id}, permanent={str(stored_permanent).lower()}")
    return 0


def prune(storage: Storage, tags: list[str], keep: int, unique_tag_prefix: str) -> int:
    doomed = select_for_pruning(list_files(storage, tags), keep, unique_tag_prefix)
    removed = 0
    for item in doomed:
        try:
            delete_file(storage, str(item["id"]))
            removed += 1
        except UploadError as error:
            print(f"::warning::Keboola files: file {item['id']} not deleted: {error}")
    print(f"Keboola files: pruned {removed} of {len(doomed)} older files, kept the newest {keep}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=600)
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("upload")
    up.add_argument("--path", type=Path, required=True)
    up.add_argument("--tag", action="append", required=True, dest="tags")
    up.add_argument("--permanent", action="store_true")
    up.add_argument("--once-tag", default="")
    pr = commands.add_parser("prune")
    pr.add_argument("--tag", action="append", required=True, dest="tags")
    pr.add_argument("--keep", type=int, required=True)
    pr.add_argument("--unique-tag-prefix", default="")
    args = parser.parse_args(argv)
    token = os.environ.get("KEBOOLA_STORAGE_TOKEN", "")
    api_url = os.environ.get("KEBOOLA_API_URL", "")
    missing = [
        name
        for name, value in (
            ("KEBOOLA_CI_TEST_RESULTS_STORAGE_TOKEN", token),
            ("KEBOOLA_CI_TEST_RESULTS_API_URL", api_url),
        )
        if not value
    ]
    if missing:
        print(f"::notice::Keboola files backup skipped, not configured: {', '.join(missing)}")
        return 0
    if args.command == "upload" and not args.path.is_file():
        print(f"::notice::Keboola files backup skipped, {args.path} does not exist")
        return 0
    try:
        storage = Storage(api_url, token, args.timeout)
        storage.verify_token()
        if args.command == "upload":
            return upload(storage, args.path, args.tags, args.permanent, args.once_tag)
        return prune(storage, args.tags, args.keep, args.unique_tag_prefix)
    except (UploadError, KeyError, ValueError, OSError) as error:
        print(f"::warning::Keboola files backup failed: {error}")
        return 0


if __name__ == "__main__":
    sys.exit(main())
