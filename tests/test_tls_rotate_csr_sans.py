from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROTATE = Path("scripts/ops/agnes-tls-rotate.sh")
_BASH = shutil.which("bash") or "bash"
_OPENSSL = shutil.which("openssl") or "openssl"
pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("openssl")), reason="bash and openssl required")


def _csr_block() -> str:
    text = ROTATE.read_text()
    start = text.index('elif [ ! -s "$CERT_DIR/privkey.pem" ]; then')
    end = text.index("# Real cert fetch.")
    return text[start:end]


def _sans(tmp_path: Path, **env: str) -> str:
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir()
    exports = "".join(f"{k}={v!r}\n" for k, v in env.items())
    prog = f"set -e\nCERT_DIR={str(cert_dir)!r}\nTLS_PRIVKEY_URL=''\n{exports}if false; then :\n" + _csr_block()
    result = subprocess.run([_BASH, "-c", prog], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    shown = subprocess.run(
        [_OPENSSL, "req", "-in", str(cert_dir / "cert.csr"), "-noout", "-text"],
        capture_output=True,
        text=True,
        check=True,
    )
    return shown.stdout


def test_csr_covers_only_the_primary_host_by_default(tmp_path):
    out = _sans(tmp_path, DOMAIN="agnes.example.com")
    assert "DNS:agnes.example.com" in out
    assert out.count("DNS:") == 1


def test_csr_adds_the_reader_host_and_the_domain_alias(tmp_path):
    out = _sans(
        tmp_path,
        DOMAIN="agnes.example.com",
        AGNES_ARTIFACTS_HOST="hub.example.com",
        DOMAIN_ALIAS="old.example.com",
    )
    assert "DNS:agnes.example.com" in out
    assert "DNS:hub.example.com" in out
    assert "DNS:old.example.com" in out


def test_csr_ignores_empty_and_inert_loopback_defaults(tmp_path):
    out = _sans(
        tmp_path,
        DOMAIN="agnes.example.com",
        AGNES_ARTIFACTS_HOST="127.0.0.1:8082",
        DOMAIN_ALIAS="",
    )
    assert out.count("DNS:") == 1


def test_csr_does_not_duplicate_a_host_equal_to_the_primary(tmp_path):
    out = _sans(tmp_path, DOMAIN="agnes.example.com", DOMAIN_ALIAS="agnes.example.com")
    assert out.count("DNS:") == 1


def test_rotator_reads_the_two_hosts_from_the_env_file():
    text = ROTATE.read_text()
    assert 'AGNES_ARTIFACTS_HOST="$(_env_get AGNES_ARTIFACTS_HOST)"' in text
    assert 'DOMAIN_ALIAS="$(_env_get DOMAIN_ALIAS)"' in text
