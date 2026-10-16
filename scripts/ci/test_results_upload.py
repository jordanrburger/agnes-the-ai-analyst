from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

RESULT_COLUMNS = [
    "run_id",
    "run_attempt",
    "workflow",
    "event",
    "head_sha",
    "base_sha",
    "pr_number",
    "job",
    "shard",
    "test_id",
    "outcome",
    "passed_on_rerun",
    "duration_s",
    "recorded_at",
]
CHANGED_FILE_COLUMNS = [
    "run_id",
    "run_attempt",
    "workflow",
    "event",
    "head_sha",
    "base_sha",
    "pr_number",
    "file_path",
    "recorded_at",
]
COVERAGE_COLUMNS = ["run_id", "head_sha", "test_id", "source_file", "recorded_at"]
COMMON_TEST_ID = "*"
SHARED_ONLY_MARKER = "*"
STACK_SUFFIXES = (".keboola.com", ".keboola.cloud")
COMMON_FILE_SHARE = 0.2
RUN_COLUMNS = [
    "run_id",
    "run_attempt",
    "workflow",
    "event",
    "head_sha",
    "base_sha",
    "pr_number",
    "job",
    "shard",
    "scope",
    "tests_collected",
    "tests_failed",
    "tests_passed_on_rerun",
    "recorded_at",
]
ARTIFACT_PREFIX = "ci-results-"
GCS_UPLOAD_BASE = "https://storage.googleapis.com/upload/storage/v1/b"
FILE_TAG = "agnes-ci-test-results"
QUEUE_REF = re.compile(r"/pr-(\d+)-")
NULL_SHA = "0" * 40


class UploadError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def node_id(classname: str, name: str) -> str:
    parts = classname.split(".") if classname else []
    module: list[str] = []
    owners: list[str] = []
    for index, part in enumerate(parts):
        if part[:1].isupper():
            owners = parts[index:]
            break
        module.append(part)
    path = "/".join(module) + ".py" if module else ""
    return "::".join(segment for segment in [path, *owners, name] if segment)


def outcome_of(case: ET.Element) -> str:
    tags = {child.tag for child in case}
    if "failure" in tags:
        return "failed"
    if "error" in tags:
        return "error"
    if "skipped" in tags:
        return "skipped"
    return "passed"


def read_reruns(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    return {line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def parse_shard_dir(directory: Path) -> tuple[str, str]:
    stem = directory.name.removeprefix(ARTIFACT_PREFIX)
    job, _, shard = stem.rpartition("-")
    return (job, shard) if job else (stem, "")


def parse_junit(directory: Path, now: str) -> list[dict[str, str]]:
    job, shard = parse_shard_dir(directory)
    reruns = read_reruns(directory / "reruns.txt")
    junit = directory / "junit.xml"
    if not junit.is_file():
        return []
    rows: list[dict[str, str]] = []
    for suite in ET.parse(junit).getroot().iter("testsuite"):
        recorded_at = suite.get("timestamp") or now
        for case in suite.findall("testcase"):
            test_id = node_id(case.get("classname", ""), case.get("name", ""))
            outcome = outcome_of(case)
            rows.append(
                {
                    "job": job,
                    "shard": shard,
                    "test_id": test_id,
                    "outcome": outcome,
                    "passed_on_rerun": str(outcome == "passed" and test_id in reruns).lower(),
                    "duration_s": case.get("time", ""),
                    "recorded_at": recorded_at,
                }
            )
    return rows


def pr_number(event: str, head_ref: str, explicit: str) -> str:
    if explicit:
        return explicit
    if event == "merge_group":
        match = QUEUE_REF.search(head_ref)
        if match:
            return match.group(1)
    return ""


def changed_files(base: str, head: str) -> list[str]:
    if not base or base == NULL_SHA or not head:
        return []
    done = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base}..{head}"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if done.returncode != 0:
        raise UploadError("git diff failed for the changed-file list")
    return [line for line in done.stdout.splitlines() if line]


def to_csv_gz(columns: list[str], rows: list[dict[str, str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writerows(rows)
    return gzip.compress(buffer.getvalue().encode("utf-8"))


class Storage:
    def __init__(self, api_url: str, token: str, timeout_s: int, retries: int = 3) -> None:
        parsed = urllib.parse.urlparse(api_url)
        host = parsed.hostname or ""
        if parsed.scheme != "https" or not host.startswith("connection.") or not host.endswith(STACK_SUFFIXES):
            raise UploadError(
                "the Keboola API URL must be https://connection.<stack> on a keboola.com or keboola.cloud host"
            )
        self.base = f"{api_url.rstrip('/')}/v2/storage"
        self.token = token
        self.deadline = time.monotonic() + timeout_s
        self.retries = retries

    def request(
        self,
        label: str,
        url: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        retries: int | None = None,
    ) -> dict:
        allowed = self.retries if retries is None else retries
        for attempt in range(allowed + 1):
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise UploadError(f"{label}: out of time")
            req = urllib.request.Request(
                url, data=data, headers=headers or {}, method="POST" if data is not None else "GET"
            )
            try:
                with urllib.request.urlopen(req, timeout=min(60, remaining)) as response:
                    body = response.read()
                    return json.loads(body) if body else {}
            except urllib.error.HTTPError as error:
                if error.code not in (408, 429) and error.code < 500:
                    raise UploadError(f"{label}: HTTP {error.code}", error.code) from None
                failure = f"HTTP {error.code}"
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                failure = f"transport failure ({type(error).__name__})"
            if attempt >= allowed:
                raise UploadError(f"{label}: {failure}")
            time.sleep(2)
        raise UploadError(f"{label}: exhausted")

    def auth(self) -> dict[str, str]:
        return {"X-StorageApi-Token": self.token}

    @staticmethod
    def form(fields: list[tuple[str, str]]) -> bytes:
        return urllib.parse.urlencode(fields).encode()

    def path(self, *parts: str) -> str:
        return "/".join([self.base, *(urllib.parse.quote(part, safe="") for part in parts)])

    def verify_token(self) -> dict:
        verified = self.request("tokens/verify", f"{self.base}/tokens/verify", headers=self.auth())
        if verified.get("isMasterToken") is True:
            raise UploadError("a master token was given; use a token limited to write on the bucket")
        return verified

    def exists(self, label: str, *parts: str) -> bool:
        try:
            self.request(label, self.path(*parts), headers=self.auth())
        except UploadError as error:
            if error.status == 404:
                return False
            raise
        return True

    def require_bucket(self, bucket: str, verified: dict) -> None:
        if not self.exists(f"bucket {bucket}", "buckets", bucket):
            raise UploadError(f"bucket {bucket} does not exist or the token cannot see it")
        permission = (verified.get("bucketPermissions") or {}).get(bucket)
        if permission not in ("write", "manage") and not verified.get("canManageBuckets"):
            raise UploadError(f"the token has no write permission on bucket {bucket}")

    def upload_file(self, payload: bytes) -> str:
        prepared = self.request(
            "files/prepare",
            f"{self.base}/files/prepare",
            data=self.form(
                [
                    ("name", "ci_test_results.csv.gz"),
                    ("sizeBytes", str(len(payload))),
                    ("federationToken", "1"),
                    ("tags[]", FILE_TAG),
                ]
            ),
            headers=self.auth(),
        )
        gcs = prepared.get("gcsUploadParams")
        if prepared.get("provider") != "gcp" or not gcs:
            raise UploadError(f"files/prepare: file storage provider '{prepared.get('provider')}' is not supported")
        self.request(
            "upload",
            f"{GCS_UPLOAD_BASE}/{urllib.parse.quote(gcs['bucket'], safe='')}/o"
            f"?uploadType=media&name={urllib.parse.quote(gcs['key'], safe='')}",
            data=payload,
            headers={
                "Authorization": f"Bearer {gcs['access_token']}",
                "Content-Type": "application/gzip",
            },
        )
        return str(prepared["id"])

    def finish_job(self, job: dict) -> dict:
        while job.get("status") != "success":
            if job.get("status") == "error":
                message = str((job.get("error") or {}).get("message", "unknown error"))[:200]
                raise UploadError(f"job {job.get('id')} failed: {message}")
            time.sleep(5)
            job = self.request("job poll", self.path("jobs", str(job["id"])), headers=self.auth())
        return job

    def create_table(self, bucket: str, table: str, columns: list[str]) -> None:
        header = gzip.compress((",".join(columns) + "\n").encode("utf-8"))
        job = self.request(
            "tables-async",
            self.path("buckets", bucket, "tables-async"),
            data=self.form([("name", table), ("dataFileId", self.upload_file(header))]),
            headers=self.auth(),
            retries=0,
        )
        self.finish_job(job)

    def ensure_table(self, bucket: str, table: str, columns: list[str]) -> bool:
        if self.exists(f"table {table}", "tables", f"{bucket}.{table}"):
            return False
        try:
            self.create_table(bucket, table, columns)
        except UploadError:
            if self.exists(f"table {table}", "tables", f"{bucket}.{table}"):
                return False
            raise
        return True

    def import_table(self, table_id: str, columns: list[str], payload: bytes) -> int | None:
        job = self.request(
            "import-async",
            self.path("tables", table_id, "import-async"),
            data=self.form(
                [("dataFileId", self.upload_file(payload)), ("incremental", "1"), ("withoutHeaders", "1")]
                + [("columns[]", column) for column in columns]
            ),
            headers=self.auth(),
            retries=0,
        )
        return (self.finish_job(job).get("results") or {}).get("importedRowsCount")


def run_context(env: dict[str, str]) -> dict[str, str]:
    event = env.get("EVENT_NAME", "")
    base = env.get("BASE_SHA", "")
    return {
        "run_id": env.get("RUN_ID", ""),
        "run_attempt": env.get("RUN_ATTEMPT", ""),
        "workflow": env.get("WORKFLOW", ""),
        "event": event,
        "head_sha": env.get("HEAD_SHA", ""),
        "base_sha": "" if base == NULL_SHA else base,
        "pr_number": pr_number(event, env.get("HEAD_REF", ""), env.get("PR_NUMBER", "")),
    }


def keep_row(row: dict[str, str]) -> bool:
    return row["outcome"] in ("failed", "error") or row["passed_on_rerun"] == "true"


def run_scope(event: str, job: str) -> str:
    if event != "merge_group" or job.startswith("cq-plus-"):
        return "full"
    return "selected"


def run_row(context: dict[str, str], parsed: list[dict[str, str]], now: str) -> dict[str, str]:
    first = parsed[0] if parsed else {"job": "", "shard": ""}
    return {
        **context,
        "job": first["job"],
        "shard": first["shard"],
        "scope": run_scope(context["event"], first["job"]),
        "tests_collected": str(len(parsed)),
        "tests_failed": str(sum(row["outcome"] in ("failed", "error") for row in parsed)),
        "tests_passed_on_rerun": str(sum(row["passed_on_rerun"] == "true" for row in parsed)),
        "recorded_at": now,
    }


def shard_dirs(results_dir: Path) -> list[Path]:
    return sorted(path for path in results_dir.iterdir() if path.is_dir())


def build_tables(
    results_dir: Path, context: dict[str, str], files: list[str], now: str
) -> tuple[list[dict[str, str]], list[dict[str, str]], list[dict[str, str]]]:
    results: list[dict[str, str]] = []
    runs: list[dict[str, str]] = []
    for directory in shard_dirs(results_dir):
        try:
            parsed = parse_junit(directory, now)
        except (ET.ParseError, OSError) as error:
            print(f"::warning::CI test results: {directory.name} skipped: {type(error).__name__}")
            continue
        if not parsed:
            continue
        runs.append(run_row(context, parsed, now))
        results.extend({**context, **row} for row in parsed if keep_row(row))
    changed = [{**context, "file_path": path, "recorded_at": now} for path in files]
    return results, changed, runs


def read_coverage(directory: Path) -> dict[str, set[str]]:
    merged: dict[str, set[str]] = {}
    for path in sorted(directory.rglob("*.json")):
        try:
            tests = json.loads(path.read_text(encoding="utf-8"))["tests"]
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"::warning::CI test coverage: {path.name} skipped: {type(error).__name__}")
            continue
        for test_id, files in tests.items():
            merged.setdefault(test_id, set()).update(files)
    return merged


def build_coverage_rows(
    coverage: dict[str, set[str]], context: dict[str, str], now: str, common_share: float = COMMON_FILE_SHARE
) -> list[dict[str, str]]:
    counts: dict[str, int] = {}
    for files in coverage.values():
        for file_path in files:
            counts[file_path] = counts.get(file_path, 0) + 1
    threshold = max(2, common_share * len(coverage))
    common = sorted(file_path for file_path, count in counts.items() if count >= threshold)
    base = {"run_id": context["run_id"], "head_sha": context["head_sha"], "recorded_at": now}
    rows = [{**base, "test_id": COMMON_TEST_ID, "source_file": file_path} for file_path in common]
    shared = set(common)
    for test_id in sorted(coverage):
        own = sorted(coverage[test_id] - shared) or [SHARED_ONLY_MARKER]
        rows.extend({**base, "test_id": test_id, "source_file": f} for f in own)
    return rows


def write_collected(results_dir: Path, out_dir: Path, now: str) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for directory in shard_dirs(results_dir):
        try:
            parsed = parse_junit(directory, now)
        except (ET.ParseError, OSError) as error:
            print(f"::warning::CI test results: {directory.name} not listed: {type(error).__name__}")
            continue
        name = directory.name.removeprefix(ARTIFACT_PREFIX)
        listing = "".join(f"{row['test_id']}\n" for row in parsed)
        (out_dir / f"collected-tests-{name}.txt.gz").write_bytes(gzip.compress(listing.encode("utf-8")))
        written += 1
    return written


TABLES = (
    ("test_results", RESULT_COLUMNS),
    ("changed_files", CHANGED_FILE_COLUMNS),
    ("test_runs", RUN_COLUMNS),
    ("test_coverage", COVERAGE_COLUMNS),
)


def check(api_url: str, token: str, bucket: str, timeout_s: int, create_tables: bool) -> int:
    try:
        storage = Storage(api_url, token, timeout_s)
        verified = storage.verify_token()
        print("token: valid, not a master token")
        storage.require_bucket(bucket, verified)
        print(f"bucket {bucket}: exists, token can write")
        for table, columns in TABLES:
            if create_tables:
                created = storage.ensure_table(bucket, table, columns)
                print(f"table {table}: {'created' if created else 'exists'}")
                continue
            state = (
                "exists"
                if storage.exists(f"table {table}", "tables", f"{bucket}.{table}")
                else "missing, created on first upload"
            )
            print(f"table {table}: {state}")
    except UploadError as error:
        print(f"check failed: {error}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("results_dir", nargs="?", type=Path)
    parser.add_argument("--coverage-dir", type=Path)
    parser.add_argument("--print-schema", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--create-tables", action="store_true")
    parser.add_argument("--collected-out", type=Path)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args(argv)
    if args.print_schema:
        print(json.dumps(dict(TABLES), indent=2))
        return 0
    if args.collected_out is not None:
        if args.results_dir is None or not args.results_dir.is_dir():
            return 0
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"collected-test lists written: {write_collected(args.results_dir, args.collected_out, now)}")
        return 0
    env = dict(os.environ)
    token = env.get("KEBOOLA_STORAGE_TOKEN", "")
    api_url = env.get("KEBOOLA_API_URL", "")
    bucket = env.get("KEBOOLA_BUCKET", "")
    missing = [
        name
        for name, value in (
            ("KEBOOLA_CI_TEST_RESULTS_STORAGE_TOKEN", token),
            ("KEBOOLA_CI_TEST_RESULTS_API_URL", api_url),
            ("KEBOOLA_CI_TEST_RESULTS_BUCKET", bucket),
        )
        if not value
    ]
    if missing:
        print(f"::notice::CI test results upload skipped, not configured: {', '.join(missing)}")
        return 1 if args.check else 0
    if args.check:
        return check(api_url, token, bucket, args.timeout, args.create_tables)
    has_results = args.results_dir is not None and args.results_dir.is_dir()
    has_coverage = args.coverage_dir is not None and args.coverage_dir.is_dir()
    if not has_results and not has_coverage:
        print("::notice::CI test results upload skipped, no result files were collected")
        return 0
    try:
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        context = run_context(env)
        try:
            files = changed_files(context["base_sha"], context["head_sha"])
        except (UploadError, subprocess.SubprocessError) as error:
            print(f"::warning::CI test results: changed files not recorded: {error}")
            files = []
        results, changed, runs = build_tables(args.results_dir, context, files, now) if has_results else ([], [], [])
        coverage = build_coverage_rows(read_coverage(args.coverage_dir), context, now) if has_coverage else []
        storage = Storage(api_url, token, args.timeout)
        storage.require_bucket(bucket, storage.verify_token())
        for (table, columns), rows in zip(TABLES, (results, changed, runs, coverage), strict=True):
            if not rows:
                print(f"{table}: no rows")
                continue
            try:
                if storage.ensure_table(bucket, table, columns):
                    print(f"{table}: created in {bucket}")
                imported = storage.import_table(f"{bucket}.{table}", columns, to_csv_gz(columns, rows))
            except (UploadError, KeyError) as error:
                print(f"::warning::CI test results: {table} upload failed: {error}")
                continue
            print(f"{table}: imported {imported if imported is not None else len(rows)} rows")
    except (UploadError, OSError) as error:
        print(f"::warning::CI test results upload failed: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
