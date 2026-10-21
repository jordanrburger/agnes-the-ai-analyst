#!/usr/bin/env python3
import argparse
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

MAX_ANNOTATIONS = 10


@dataclass(frozen=True)
class Failure:
    test_id: str
    file: str
    message: str


def _escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(value: str) -> str:
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def _locate(case: ET.Element) -> tuple[str, list[str]]:
    parts = case.get("classname", "").split(".")
    for end in range(len(parts), 0, -1):
        candidate = "/".join(parts[:end]) + ".py"
        if Path(candidate).is_file():
            return case.get("file") or candidate, parts[end:]
    return case.get("file") or "", []


def read_failures(junit: Path) -> list[Failure]:
    root = ET.parse(junit).getroot()
    failures = []
    for case in root.iter("testcase"):
        problem = case.find("failure")
        if problem is None:
            problem = case.find("error")
        if problem is None:
            continue
        file, classes = _locate(case)
        name = case.get("name", "")
        test_id = "::".join([file, *classes, name]) if file else f"{case.get('classname', '')}::{name}"
        message = (problem.get("message") or problem.text or "").strip().splitlines()
        failures.append(Failure(test_id, file, message[0][:300] if message else ""))
    return failures


def annotations(failures: list[Failure], shard: str) -> list[str]:
    title = _escape_property(f"{shard} failed")
    if not failures:
        return [
            f"::error title={title}::{_escape_data(f'{shard} failed with no failing test in its report: a timeout, a crash or a collection error. Read the job log.')}"
        ]
    lines = []
    for failure in failures[:MAX_ANNOTATIONS]:
        location = f"file={_escape_property(failure.file)}," if failure.file else ""
        lines.append(f"::error {location}title={title}::{_escape_data(f'{failure.test_id}: {failure.message}')}")
    if len(failures) > MAX_ANNOTATIONS:
        rest = len(failures) - MAX_ANNOTATIONS
        lines.append(
            f"::error title={title}::{_escape_data(f'{rest} more failing tests in {shard}; the job summary lists them all.')}"
        )
    return lines


def read_reruns(report: Path) -> list[str]:
    return [line.strip() for line in report.read_text(encoding="utf-8").splitlines() if line.strip()]


def rerun_annotations(reruns: list[str], shard: str) -> list[str]:
    title = _escape_property(f"{shard} reran a test")
    unique = list(dict.fromkeys(reruns))
    lines = [
        f"::warning title={title}::{_escape_data(f'{test_id} failed once and passed on its rerun: a flaky or order-dependent test. Fix it; the rerun only keeps the queue moving.')}"
        for test_id in unique[:MAX_ANNOTATIONS]
    ]
    if len(unique) > MAX_ANNOTATIONS:
        rest = len(unique) - MAX_ANNOTATIONS
        lines.append(
            f"::warning title={title}::{_escape_data(f'{rest} more tests in {shard} passed only on their rerun; the job summary lists them all.')}"
        )
    return lines


def summary(failures: list[Failure], shard: str) -> str:
    if not failures:
        return f"### {shard} failed\n\nNo failing test in its report: a timeout, a crash or a collection error.\n"
    rows = "\n".join(f"- `{f.test_id}` — {f.message}" for f in failures)
    return f"### {shard} failed: {len(failures)} tests\n\n{rows}\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Report a shard's failing tests as workflow annotations and a job summary."
    )
    parser.add_argument("junit", type=Path, nargs="?")
    parser.add_argument("--shard", required=True)
    parser.add_argument("--reruns", type=Path, help="A --rerun-report file; reports its tests instead of failures.")
    args = parser.parse_args()

    if args.reruns is not None:
        reruns = read_reruns(args.reruns) if args.reruns.is_file() else []
        for line in rerun_annotations(reruns, args.shard):
            print(line)
        step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if step_summary and reruns:
            with open(step_summary, "a", encoding="utf-8") as handle:
                rows = "\n".join(f"- `{test_id}`" for test_id in dict.fromkeys(reruns))
                handle.write(f"### {args.shard}: {len(set(reruns))} tests passed only on their rerun\n\n{rows}\n")
        return 0

    try:
        failures = read_failures(args.junit) if args.junit is not None and args.junit.is_file() else []
    except ET.ParseError:
        failures = []

    for line in annotations(failures, args.shard):
        print(line)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as handle:
            handle.write(summary(failures, args.shard))
    return 0


if __name__ == "__main__":
    sys.exit(main())
