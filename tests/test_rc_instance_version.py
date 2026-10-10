from __future__ import annotations

import importlib.util
import json
import sys
import urllib.error
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


iv = _load("rc_instance_version_under_test", "scripts/rc/instance_version.py")

ANSWER = {
    "version": "1.5.0",
    "channel": "stable",
    "image_tag": "rapid",
    "delivery_channel": "rc",
    "build_tag": "stable-2026.10.3",
    "deployed_at": "2026-10-02T00:41:00+00:00",
    "extra": "ignored",
}


def test_read_version_keeps_the_known_fields():
    calls = []

    def fetch(url, timeout_s):
        calls.append((url, timeout_s))
        return ANSWER

    answer = iv.read_version("https://rc.example.com/", attempts=3, delay_s=0, timeout_s=7, fetch=fetch)
    assert calls == [("https://rc.example.com/api/version", 7)]
    assert answer["build_tag"] == "stable-2026.10.3"
    assert "extra" not in answer


def test_read_version_retries_then_answers():
    attempts = iter([urllib.error.URLError("down"), TimeoutError(), ANSWER])
    slept = []

    def fetch(url, timeout_s):
        item = next(attempts)
        if isinstance(item, Exception):
            raise item
        return item

    answer = iv.read_version(
        "https://rc.example.com", attempts=3, delay_s=4, timeout_s=1, fetch=fetch, sleep=slept.append
    )
    assert answer["version"] == "1.5.0"
    assert slept == [4, 4]


def test_read_version_gives_up():
    def fetch(url, timeout_s):
        raise urllib.error.URLError("down")

    with pytest.raises(iv.VersionError, match="after 2 attempts"):
        iv.read_version("https://rc.example.com", attempts=2, delay_s=0, timeout_s=1, fetch=fetch, sleep=lambda _: None)


def test_mismatch_names_both_builds():
    problem = iv.mismatch({"build_tag": "stable-2026.10.2"}, "stable-2026.10.3")
    assert "stable-2026.10.2" in problem and "stable-2026.10.3" in problem
    assert iv.mismatch({"build_tag": "stable-2026.10.3"}, "stable-2026.10.3") is None
    assert iv.mismatch({"build_tag": "anything"}, None) is None


def _main(monkeypatch, tmp_path, answer, *extra):
    monkeypatch.setattr(iv, "fetch_json", lambda url, timeout_s: answer)
    out = tmp_path / "version.json"
    argv = [
        "--url",
        "https://rc.example.com",
        "--out",
        str(out),
        "--attempts",
        "1",
        "--delay-s",
        "0",
        "--timeout-s",
        "1",
    ]
    return iv.main([*argv, *extra]), out


def test_cli_records_the_answer_and_the_digest(monkeypatch, tmp_path):
    code, out = _main(
        monkeypatch, tmp_path, ANSWER, "--expect-build-tag", "stable-2026.10.3", "--digest", "sha256:" + "b" * 64
    )
    assert code == iv.EXIT_OK
    record = json.loads(out.read_text())
    assert record["build_tag"] == "stable-2026.10.3"
    assert record["digest"] == "sha256:" + "b" * 64


def test_cli_fails_on_another_build_but_still_records_it(monkeypatch, tmp_path, capsys):
    code, out = _main(
        monkeypatch, tmp_path, {**ANSWER, "build_tag": "stable-2026.10.1"}, "--expect-build-tag", "stable-2026.10.3"
    )
    assert code == iv.EXIT_MISMATCH
    assert json.loads(out.read_text())["build_tag"] == "stable-2026.10.1"
    assert "::error::the instance runs build 'stable-2026.10.1'" in capsys.readouterr().out


def test_cli_refuses_plain_http(tmp_path):
    out = tmp_path / "v.json"
    argv = [
        "--url",
        "http://rc.example.com",
        "--out",
        str(out),
        "--attempts",
        "1",
        "--delay-s",
        "0",
        "--timeout-s",
        "1",
    ]
    assert iv.main(argv) == iv.EXIT_UNREACHABLE
    assert not out.exists()
