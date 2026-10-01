from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROTATE = Path("scripts/ops/agnes-tls-rotate.sh")
_BASH = shutil.which("bash") or "bash"
_OPENSSL = shutil.which("openssl") or "openssl"
pytestmark = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("openssl")), reason="bash and openssl required")


def _helpers() -> str:
    text = ROTATE.read_text()
    return text[text.index("desired_sans() {") : text.index("# Three modes (decided")]


def _csr_block() -> str:
    text = ROTATE.read_text()
    return text[text.index('elif [ ! -s "$CERT_DIR/privkey.pem" ]; then') : text.index("# Real cert fetch.")]


def _selfsign_block() -> str:
    text = ROTATE.read_text()
    start = text.index("    openssl req -x509")
    return text[start : text.index("    chmod 644", start)]


def _sans(tmp_path: Path, **env: str) -> str:
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir()
    exports = "".join(f"{k}={v!r}\n" for k, v in env.items())
    prog = f"set -e\nCERT_DIR={str(cert_dir)!r}\nTLS_PRIVKEY_URL=''\n{exports}" + _helpers() + "if false; then :\n" + _csr_block()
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


def _run(tmp_path: Path, body: str, **env: str) -> subprocess.CompletedProcess:
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir(exist_ok=True)
    exports = "".join(f"{k}={v!r}\n" for k, v in env.items())
    prog = f"set -e\nCERT_DIR={str(cert_dir)!r}\n{exports}" + _helpers() + body
    return subprocess.run([_BASH, "-c", prog], capture_output=True, text=True, timeout=60)


def _text(path: Path, kind: str) -> str:
    sub = "req" if kind == "csr" else "x509"
    return subprocess.run([_OPENSSL, sub, "-in", str(path), "-noout", "-text"], capture_output=True, text=True, check=True).stdout


def _existing_key_and_cert(tmp_path: Path) -> Path:
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir(exist_ok=True)
    subprocess.run(
        [_OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(cert_dir / "privkey.pem"),
         "-out", str(cert_dir / "fullchain.pem"), "-days", "30", "-subj", "/CN=agnes.example.com",
         "-addext", "subjectAltName=DNS:agnes.example.com"],
        capture_output=True, check=True,
    )
    return cert_dir


def _regen_body() -> str:
    text = ROTATE.read_text()
    start = text.index('if [ -s "$CERT_DIR/privkey.pem" ] && [ -s "$CERT_DIR/fullchain.pem" ]; then')
    return text[start : text.index("# Real cert fetch.")]


def test_existing_key_with_uncovered_hosts_regenerates_the_csr_and_keeps_the_key(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    key_before = (cert_dir / "privkey.pem").read_bytes()
    result = _run(tmp_path, _regen_body(), DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com")
    assert result.returncode == 0, result.stderr
    assert (cert_dir / "privkey.pem").read_bytes() == key_before
    out = _text(cert_dir / "cert.csr", "csr")
    assert "DNS:agnes.example.com" in out and "DNS:hub.example.com" in out
    assert "submit" in result.stdout and "cert.csr" in result.stdout


def test_existing_key_with_covered_hosts_leaves_the_csr_alone(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    result = _run(tmp_path, _regen_body(), DOMAIN="agnes.example.com")
    assert result.returncode == 0, result.stderr
    assert not (cert_dir / "cert.csr").exists()


def test_regeneration_is_idempotent_once_the_csr_covers_the_hosts(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    env = {"DOMAIN": "agnes.example.com", "AGNES_ARTIFACTS_HOST": "hub.example.com"}
    _run(tmp_path, _regen_body(), **env)
    first = (cert_dir / "cert.csr").read_bytes()
    second = _run(tmp_path, _regen_body(), **env)
    assert (cert_dir / "cert.csr").read_bytes() == first
    assert "regenerated" not in second.stdout


def test_self_signed_fallback_carries_the_extra_hosts(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    (cert_dir / "fullchain.pem").unlink()
    body = 'CN="$DOMAIN"\nSUBJECT="/CN=$CN"\n' + _selfsign_block()
    result = _run(tmp_path, body, DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com", DOMAIN_ALIAS="old.example.com")
    assert result.returncode == 0, result.stderr
    out = _text(cert_dir / "fullchain.pem", "cert")
    for host in ("agnes.example.com", "hub.example.com", "old.example.com"):
        assert f"DNS:{host}" in out


def _cert(path: Path, key: Path, sans: list[str], *, ca: tuple[Path, Path] | None = None, days: int = 30) -> Path:
    san = ",".join(f"DNS:{name}" for name in sans)
    if ca is None:
        subprocess.run(
            [_OPENSSL, "req", "-x509", "-key", str(key), "-out", str(path), "-days", str(days),
             "-subj", f"/CN={sans[0]}", "-addext", f"subjectAltName={san}"],
            capture_output=True, check=True,
        )
        return path
    csr = path.with_suffix(".csr")
    ext = path.with_suffix(".ext")
    ext.write_text(f"subjectAltName={san}\n")
    subprocess.run(
        [_OPENSSL, "req", "-new", "-key", str(key), "-out", str(csr), "-subj", f"/CN={sans[0]}"],
        capture_output=True, check=True,
    )
    subprocess.run(
        [_OPENSSL, "x509", "-req", "-in", str(csr), "-CA", str(ca[0]), "-CAkey", str(ca[1]), "-CAcreateserial",
         "-out", str(path), "-days", str(days), "-extfile", str(ext)],
        capture_output=True, check=True,
    )
    return path


def _ca(tmp_path: Path) -> tuple[Path, Path]:
    ca_key = tmp_path / "ca.key"
    ca_cert = tmp_path / "ca.pem"
    subprocess.run(
        [_OPENSSL, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca_cert),
         "-days", "30", "-subj", "/CN=Test Corporate CA"],
        capture_output=True, check=True,
    )
    return ca_cert, ca_key


def _refetch_fn() -> str:
    text = ROTATE.read_text()
    fn = text[text.index("refetch() {") : text.index("# Private key handling.")]
    return fn.replace("/usr/local/bin/tls-fetch.sh", "fake_fetch")


def _install_from(tmp_path: Path, fetched: Path, **env: str) -> subprocess.CompletedProcess:
    body = (
        f"fake_fetch() {{ cp {str(fetched)!r} \"$2\"; }}\n"
        "CHANGED=0\nTMP=$(mktemp)\n"
        + _refetch_fn()
        + 'rc=0\nrefetch url "$CERT_DIR/fullchain.pem" 644 cert || rc=$?\necho "rc=$rc changed=$CHANGED"\n'
    )
    return _run(tmp_path, body, **env)


def test_fetched_fullchain_missing_a_host_the_current_cert_covers_is_refused(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    current = _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca)
    before = current.read_bytes()
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com")
    assert result.returncode == 0, result.stderr
    assert "rc=2 changed=0" in result.stdout
    assert (cert_dir / "fullchain.pem").read_bytes() == before
    assert "hub.example.com" in result.stderr and "NOT installed" in result.stderr


def test_fetched_fullchain_covering_every_host_is_installed(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com")
    assert result.returncode == 0, result.stderr
    assert "rc=0 changed=1" in result.stdout
    assert (cert_dir / "fullchain.pem").read_bytes() == fetched.read_bytes()
    assert "ERROR" not in result.stderr


def test_fetched_fullchain_replaces_a_self_signed_bring_up_cert_even_when_short_of_a_host(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"])
    ca = _ca(tmp_path)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com")
    assert result.returncode == 0, result.stderr
    assert "rc=0 changed=1" in result.stdout
    assert (cert_dir / "fullchain.pem").read_bytes() == fetched.read_bytes()
    assert "hub.example.com" in result.stderr and "installing it anyway" in result.stderr


def test_a_renewal_missing_the_same_host_as_the_current_cert_is_still_installed(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca, days=60)
    result = _install_from(tmp_path, fetched, DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com")
    assert result.returncode == 0, result.stderr
    assert "rc=0 changed=1" in result.stdout
    assert (cert_dir / "fullchain.pem").read_bytes() == fetched.read_bytes()


def test_the_fullchain_call_site_treats_a_refusal_differently_from_a_fetch_failure():
    text = ROTATE.read_text()
    assert 'refetch "$TLS_FULLCHAIN_URL" "$CERT_DIR/fullchain.pem" 644 cert || FULLCHAIN_RC=$?' in text
    assert 'if [ "$FULLCHAIN_RC" -eq 1 ]; then' in text
