from __future__ import annotations

import base64
import importlib.util
import json
import sys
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


scan = _load("rc_scan_secrets_under_test", "scripts/rc/scan_secrets.py")


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


FAKE_JWT = f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'sub': 'u-1', 'typ': 'pat'})}.c2lnbmF0dXJlLW5vdC1yZWFs"

HITS = [
    pytest.param(FAKE_JWT, "jwt", id="agnes-pat-jwt"),
    pytest.param("Authorization: Bearer " + "a1B2" * 8, "bearer", id="bearer"),
    pytest.param("authorization: Basic dXNlcjpwYXNzd29yZA==", "authorization-header", id="authorization-basic"),
    pytest.param("GET /reset?token=abcdefghijklmnop&x=1", "credential-assignment", id="token-query"),
    pytest.param("ws ticket=Zm9vYmFyYmF6cXV4MTIz", "credential-assignment", id="ticket"),
    pytest.param('{"password": "correct-horse-battery"}', "credential-assignment", id="json-password"),
    pytest.param("API_KEY=abcdef0123456789", "credential-assignment", id="api-key-upper"),
    pytest.param("secret='s3cr3t-v4lue-long'", "credential-assignment", id="secret-quoted"),
    pytest.param("key sk-ant-" + "x" * 30, "sk-key", id="sk"),
    pytest.param("ghp_" + "A1" * 18, "github-token", id="ghp"),
    pytest.param("github_pat_" + "a1_" * 20, "github-token", id="github-pat"),
    pytest.param("setup st_" + "Ab1-" * 16, "agnes-setup-token", id="agnes-setup-token"),
    pytest.param("AbcDef1234567890xyzQ.QwErTy0987654321zxcV.MnBvCx5647382910lkjH", "jws-like", id="jws-like"),
]

MISSES = [
    pytest.param("tests.remote.test_artifacts_flag_off.TestToolsListHidesArtifactTools", id="dotted-test-id"),
    pytest.param("password: must be at least 12 characters", id="password-prose"),
    pytest.param("missing Authorization: header", id="authorization-prose"),
    pytest.param("token_hash=abcdefabcdefabcdef", id="token-hash-key"),
    pytest.param("ticket_id=1234567890123", id="ticket-id-key"),
    pytest.param("password=short", id="short-value"),
    pytest.param("ghp_short sk-short st_short", id="short-prefixes"),
    pytest.param("task-sk-something-quite-long-here", id="sk-inside-word"),
    pytest.param("Bearer realm", id="bearer-realm"),
]


@pytest.mark.parametrize(("text", "name"), HITS)
def test_pattern_hits(text: str, name: str) -> None:
    assert name in scan.find_secrets(text)


@pytest.mark.parametrize("text", MISSES)
def test_pattern_misses(text: str) -> None:
    assert scan.find_secrets(text) == []


def test_every_pattern_has_a_hit_case() -> None:
    covered = {param.values[1] for param in HITS}
    assert covered == set(scan.PATTERN_NAMES)


@pytest.mark.parametrize(("text", "name"), HITS)
def test_redact_removes_the_value(text: str, name: str) -> None:
    redacted = scan.redact(text)
    assert f"[redacted: {name}]" in redacted or "[redacted: " in redacted
    assert scan.find_secrets(redacted) == []


def test_redact_keeps_the_key_and_surroundings() -> None:
    assert scan.redact("x access_token=abcdefghijklmnop&y=1") == "x access_token=[redacted: credential-assignment]&y=1"
    assert scan.redact(f"Authorization: Bearer {FAKE_JWT}") == "Authorization: Bearer [redacted: jwt]"


def test_allow_skips_a_known_fixture() -> None:
    allow = scan.compile_allow([r"^c2lnbmF0dXJl|^eyJhbGciOiAiSFMyNTYi"])
    assert scan.find_secrets(FAKE_JWT, allow) == []
    assert scan.redact(FAKE_JWT, allow) == FAKE_JWT
    assert scan.find_secrets("ghp_" + "A1" * 18, allow) == ["github-token"]


def test_scan_text_reports_line_numbers() -> None:
    text = "clean\n" + FAKE_JWT + "\nclean\npassword=abcdefghijklmn\n"
    assert scan.scan_text(text) == [(2, "jwt"), (4, "credential-assignment")]


def test_cli_clean_file_exits_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "junit.xml"
    target.write_text("<testsuites><testcase name='ok'/></testsuites>\n", encoding="utf-8")
    assert scan.main([str(target)]) == 0
    assert capsys.readouterr().out == ""


def test_cli_hit_prints_location_and_name_never_the_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "junit.xml"
    target.write_text(f"ok\nmessage='{FAKE_JWT}'\n", encoding="utf-8")
    assert scan.main([str(target)]) == 1
    out = capsys.readouterr().out
    assert out == f"{target}:2: jwt\n"
    assert FAKE_JWT not in out


def test_cli_allow_option(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "fixture.txt"
    target.write_text(FAKE_JWT + "\n", encoding="utf-8")
    assert scan.main(["--allow", "c2lnbmF0dXJlLW5vdC1yZWFs$", str(target)]) == 0
    assert capsys.readouterr().out == ""


def test_cli_invalid_allow_regex_exits_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "f.txt"
    target.write_text("clean\n", encoding="utf-8")
    assert scan.main(["--allow", "(", str(target)]) == 2
    assert "invalid --allow regex" in capsys.readouterr().err


def test_cli_missing_file_exits_two_even_with_hits(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    hit = tmp_path / "hit.txt"
    hit.write_text(FAKE_JWT + "\n", encoding="utf-8")
    missing = tmp_path / "missing.xml"
    assert scan.main([str(hit), str(missing)]) == 2
    captured = capsys.readouterr()
    assert f"{hit}:1: jwt" in captured.out
    assert f"{missing}: unreadable (FileNotFoundError)" in captured.err


def test_cli_directory_is_unreadable(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert scan.main([str(tmp_path)]) == 2
    assert "unreadable" in capsys.readouterr().err


JUNIT_WITH_SECRETS = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<testsuites><testsuite name="s"><testcase name="t">'
    f'<failure message="Authorization: Bearer {"a1B2" * 8}">trace</failure>'
    f"<system-out><![CDATA[leaked {FAKE_JWT} <b>]]></system-out>"
    '<system-err message="{&quot;password&quot;: &quot;correct-horse-battery&quot;}"/>'
    "</testcase></testsuite></testsuites>\n"
)


def test_redact_in_place_clears_junit_attributes_cdata_and_escaped_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "junit.xml"
    target.write_text(JUNIT_WITH_SECRETS, encoding="utf-8")
    assert scan.main(["--redact-in-place", str(target)]) == 0
    out = capsys.readouterr().out
    assert FAKE_JWT not in out and "a1B2" * 8 not in out and "correct-horse" not in out
    assert "bearer" in out and "jwt" in out and "credential-assignment" in out
    rewritten = target.read_text(encoding="utf-8")
    assert rewritten.startswith("<?xml version='1.0' encoding='utf-8'?>")
    assert "[redacted: jwt]" in rewritten and "&lt;b&gt;" in rewritten
    assert scan.main([str(target)]) == 0
    import xml.etree.ElementTree as ET

    ET.parse(target)


def test_redact_in_place_leaves_a_clean_file_byte_identical(tmp_path: Path) -> None:
    target = tmp_path / "junit.xml"
    body = "<testsuites><testcase name='ok'/></testsuites>\n"
    target.write_text(body, encoding="utf-8")
    assert scan.main(["--redact-in-place", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == body


def test_redact_in_place_handles_plain_text(tmp_path: Path) -> None:
    target = tmp_path / "summary.md"
    target.write_text(f"ok\ntoken: {FAKE_JWT}\n", encoding="utf-8")
    assert scan.main(["--redact-in-place", str(target)]) == 0
    assert FAKE_JWT not in target.read_text(encoding="utf-8")


def test_redact_in_place_exits_one_when_a_hit_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "junit.xml"
    target.write_text(JUNIT_WITH_SECRETS, encoding="utf-8")
    monkeypatch.setattr(scan, "redact", lambda text, allow=(): text)
    assert scan.main(["--redact-in-place", str(target)]) == 1
    assert "still holds a secret-like string" in capsys.readouterr().err


def test_redact_in_place_missing_file_exits_two(tmp_path: Path) -> None:
    assert scan.main(["--redact-in-place", str(tmp_path / "missing.xml")]) == 2
