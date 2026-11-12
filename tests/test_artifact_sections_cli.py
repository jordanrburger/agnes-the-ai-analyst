from __future__ import annotations

from typer.testing import CliRunner

from cli.commands import artifact_page


class _Response:
    status_code = 200

    def json(self):
        return {"revision": 2, "published_version": 2, "replayed": False, "head_version": 2, "head_pinned": False}


def _run(monkeypatch, path, content: bytes):
    sent: list[dict] = []
    monkeypatch.setattr("cli.commands.artifact._resolve_ref", lambda ctx, value: value)
    monkeypatch.setattr(artifact_page, "api_put", lambda url, **kwargs: sent.append(kwargs["json"]) or _Response())
    path.write_bytes(content)
    args = ["section-update", "art1", "home", "sec_0123456789abcdef", "--markdown", str(path)]
    args += ["--expected-sha256", "0" * 64, "--base-version", "1", "--idempotency-key", "k"]
    return CliRunner().invoke(artifact_page.page_app, args), sent


def test_the_section_file_is_sent_as_strict_utf8_without_newline_conversion(monkeypatch, tmp_path):
    result, sent = _run(monkeypatch, tmp_path / "s.md", b"\xef\xbb\xbf# A\r\nx\r\ny")
    assert result.exit_code == 0, result.output
    assert sent[0]["markdown"] == "﻿# A\r\nx\r\ny"


def test_a_section_file_that_is_not_utf8_is_refused_before_anything_is_sent(monkeypatch, tmp_path):
    result, sent = _run(monkeypatch, tmp_path / "s.md", b"# A\xff\n")
    assert result.exit_code != 0
    assert sent == []
