from __future__ import annotations

import os
import pty
import select
import shutil
import subprocess
import sys
import time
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
            [_OPENSSL, "req", "-x509", "-new", "-key", str(key), "-out", str(path), "-days", str(days),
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


_HOSTS = {"DOMAIN": "agnes.example.com", "AGNES_ARTIFACTS_HOST": "hub.example.com"}


def _key(path: Path, kind: str) -> Path:
    if kind == "ec":
        cmd = [_OPENSSL, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(path)]
    else:
        cmd = [_OPENSSL, "genrsa", "-out", str(path), "2048"]
    subprocess.run(cmd, capture_output=True, check=True)
    return path


def _covers(tmp_path: Path, sans: list[str], domain: str) -> bool:
    cert_dir = _existing_key_and_cert(tmp_path)
    cert = _cert(tmp_path / "probe.pem", cert_dir / "privkey.pem", sans)
    result = _run(
        tmp_path, f'if covers_sans cert {str(cert)!r} "$DOMAIN"; then echo yes; else echo no; fi\n', DOMAIN=domain
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip() == "yes"


def test_a_wildcard_fullchain_replaces_an_explicit_ca_certificate(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["*.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=0 changed=1" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == fetched.read_bytes()
    assert "ERROR" not in result.stderr


def test_an_installed_wildcard_ca_certificate_is_kept_over_one_dropping_the_reader_host(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    current = _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["*.example.com"], ca=ca)
    before = current.read_bytes()
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=2 changed=0" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == before
    assert "hub.example.com" in result.stderr and "NOT installed" in result.stderr


def test_a_wildcard_covers_a_host_one_label_below_it(tmp_path):
    assert _covers(tmp_path, ["*.example.com"], "hub.example.com")


@pytest.mark.parametrize(
    ("san", "domain"),
    [("*.example.com", "example.com"), ("*.example.com", "a.b.example.com"), ("*.com", "example.com")],
)
def test_a_wildcard_does_not_cover_the_bare_parent_a_deeper_name_or_a_second_level_name(tmp_path, san, domain):
    assert not _covers(tmp_path, [san], domain)


def test_a_san_differing_only_in_case_covers_the_host(tmp_path):
    assert _covers(tmp_path, ["AGNES.Example.COM"], "agnes.example.com")
    cert_dir = tmp_path / "certs"
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["AGNES.example.com", "Hub.Example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=0 changed=1" in result.stdout, result.stderr
    assert "ERROR" not in result.stderr


def test_a_ca_certificate_expiring_within_two_days_is_replaced_with_a_warning(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca, days=1)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=0 changed=1" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == fetched.read_bytes()
    assert "hub.example.com" in result.stderr and "installing it anyway" in result.stderr


def test_a_ca_certificate_with_three_days_left_is_still_kept(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    current = _cert(
        cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca, days=3
    )
    before = current.read_bytes()
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=2 changed=0" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == before


@pytest.mark.parametrize("kind", ["rsa", "ec"])
def test_an_installed_certificate_for_another_key_is_replaced(tmp_path, kind):
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir()
    key = _key(cert_dir / "privkey.pem", kind)
    other = _key(tmp_path / "other.key", kind)
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", other, ["agnes.example.com", "hub.example.com"], ca=ca)
    fetched = _cert(tmp_path / "fetched.pem", key, ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=0 changed=1" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == fetched.read_bytes()
    assert "installing it anyway" in result.stderr
    assert "PRIVATE KEY" not in result.stdout + result.stderr


@pytest.mark.parametrize("kind", ["rsa", "ec"])
def test_an_installed_certificate_matching_the_key_is_kept(tmp_path, kind):
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir()
    key = _key(cert_dir / "privkey.pem", kind)
    ca = _ca(tmp_path)
    current = _cert(cert_dir / "fullchain.pem", key, ["agnes.example.com", "hub.example.com"], ca=ca)
    before = current.read_bytes()
    fetched = _cert(tmp_path / "fetched.pem", key, ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=2 changed=0" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == before


def test_without_a_key_file_the_key_condition_does_not_apply(tmp_path):
    cert_dir = tmp_path / "certs"
    cert_dir.mkdir()
    key = _key(tmp_path / "elsewhere.key", "ec")
    ca = _ca(tmp_path)
    current = _cert(cert_dir / "fullchain.pem", key, ["agnes.example.com", "hub.example.com"], ca=ca)
    before = current.read_bytes()
    fetched = _cert(tmp_path / "fetched.pem", key, ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "rc=2 changed=0" in result.stdout, result.stderr
    assert (cert_dir / "fullchain.pem").read_bytes() == before


def test_the_operator_is_told_to_publish_a_certificate_for_every_host_not_to_sign_a_possibly_absent_csr(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    ca = _ca(tmp_path)
    _cert(cert_dir / "fullchain.pem", cert_dir / "privkey.pem", ["agnes.example.com", "hub.example.com"], ca=ca)
    fetched = _cert(tmp_path / "fetched.pem", cert_dir / "privkey.pem", ["agnes.example.com"], ca=ca)
    result = _install_from(tmp_path, fetched, **_HOSTS)
    assert "DNS:agnes.example.com,DNS:hub.example.com" in result.stderr
    assert "Have the certificate authority sign" not in result.stderr


@pytest.mark.parametrize("literal", ["10.0.0.1", "::ffff:10.0.0.1"])
def test_a_wildcard_never_covers_an_ip_literal(tmp_path, literal):
    assert not _covers(tmp_path, ["*.0.0.1"], literal)


def _run_on_terminal(prog: str, seconds: float) -> tuple[int | None, str]:
    controller, terminal = pty.openpty()
    child = subprocess.Popen(
        [sys.executable, "-c", "import os, sys; os.login_tty(int(sys.argv[1])); os.execv(sys.argv[2], sys.argv[2:])",
         str(terminal), _BASH, "-c", prog],
        pass_fds=(terminal,),
    )
    os.close(terminal)
    output = b""
    deadline = time.monotonic() + seconds
    try:
        while child.poll() is None and time.monotonic() < deadline:
            if select.select([controller], [], [], 0.1)[0]:
                try:
                    output += os.read(controller, 4096)
                except OSError:
                    break
        try:
            child.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            return None, output.decode(errors="replace")
        while select.select([controller], [], [], 0.1)[0]:
            try:
                chunk = os.read(controller, 4096)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
        return child.returncode, output.decode(errors="replace")
    finally:
        os.close(controller)


def test_an_encrypted_key_is_a_mismatch_without_waiting_for_a_passphrase_on_a_terminal(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    encrypted = tmp_path / "encrypted.key"
    subprocess.run(
        [_OPENSSL, "pkey", "-in", str(cert_dir / "privkey.pem"), "-aes256", "-passout", "pass:throwaway",
         "-out", str(encrypted)],
        capture_output=True, check=True,
    )
    probe = f"certificate_matches_key {str(cert_dir / 'fullchain.pem')!r} {str(encrypted)!r}"
    prog = "set -e\n" + _helpers() + f"if {probe}; then echo rc=0; else echo rc=1; fi\n"
    status, output = _run_on_terminal(prog, 10)
    assert status == 0, output
    assert "rc=1" in output
    no_tty = subprocess.run(
        [_BASH, "-c", prog], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, check=False
    )
    assert "rc=1" in no_tty.stdout, no_tty.stderr


def _encrypt_key(cert_dir: Path) -> None:
    encrypted = cert_dir / "privkey.enc"
    subprocess.run(
        [_OPENSSL, "pkey", "-in", str(cert_dir / "privkey.pem"), "-aes256", "-passout", "pass:throwaway",
         "-out", str(encrypted)],
        capture_output=True, check=True,
    )
    encrypted.replace(cert_dir / "privkey.pem")


def _on_terminal(tmp_path: Path, body: str, **env: str) -> tuple[int | None, str]:
    exports = "".join(f"{k}={v!r}\n" for k, v in env.items())
    prog = f"set -e\nCERT_DIR={str(tmp_path / 'certs')!r}\n{exports}" + _helpers() + body
    return _run_on_terminal(prog, 20)


def test_regenerating_the_csr_from_an_encrypted_key_reports_instead_of_prompting(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    _encrypt_key(cert_dir)
    status, output = _on_terminal(tmp_path, _regen_body(), DOMAIN="agnes.example.com", AGNES_ARTIFACTS_HOST="hub.example.com")
    assert status == 0, output
    assert "cannot be read without a passphrase" in output
    assert not (cert_dir / "cert.csr").exists()


def test_self_signing_with_an_encrypted_key_fails_instead_of_prompting(tmp_path):
    cert_dir = _existing_key_and_cert(tmp_path)
    _encrypt_key(cert_dir)
    (cert_dir / "fullchain.pem").unlink()
    body = 'CN="$DOMAIN"\nSUBJECT="/CN=$CN"\n' + _selfsign_block()
    status, output = _on_terminal(tmp_path, body, DOMAIN="agnes.example.com")
    assert status is not None and status != 0, output
