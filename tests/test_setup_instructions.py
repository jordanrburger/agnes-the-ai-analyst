"""Tests for the THIN setup-instructions template + resolver.

The install prompt is a stub now: preamble + token pre-check, step 1
install the CLI, step 2 `agnes onboard`, step 3 restart Claude Code,
step 4 confirm. Everything that used to be an English program executed by
the agent (workspace triage, catalog smoke, git/claude preflight,
marketplace bootstrap, diagnose, connector tiles) lives inside
`agnes onboard` — see
`docs/superpowers/specs/2026-08-19-thin-install-prompt-design.md`.

Two pieces survive from the fat prompt and are still pinned here:

  * `_install_cli_lines` — both variants (curl-then-local-install when a
    private CA is bootstrapped, plain `uv tool install` otherwise) plus the
    missing-uv and PATH recovery hints.
  * `_tls_trust_block` — the cross-platform trust bootstrap. It cannot move
    into the CLI (it runs *before* the CLI can be downloaded), so the
    self-signed scenario stays automatic: a PEM in, step 0 out.

`{wheel_filename}`, `plugin_install_names` and `connector_manifest` are
still accepted by `resolve_lines()` / `render_setup_instructions()` for
caller compatibility, but are ignored — the tests below pin that too.
"""


# ---------------------------------------------------------------------------
# Accepted-but-ignored kwargs / placeholder plumbing
# ---------------------------------------------------------------------------


def test_render_setup_instructions_wires_all_placeholders():
    from app.web.setup_instructions import render_setup_instructions

    out = render_setup_instructions(
        server_url="https://agnes.example.com",
        token="T-123",
        wheel_filename="agnes_the_ai_analyst-2.0.0-py3-none-any.whl",
    )
    assert "{server_url}" not in out
    assert "{token}" not in out
    assert "{wheel_filename}" not in out
    assert "https://agnes.example.com/cli/download" in out
    # The token is delivered out-of-band (written to ~/.agnes/token before
    # this prompt is generated) — its raw value must NEVER appear in the
    # rendered text, even though the `token` kwarg is still accepted for
    # backward compatibility.
    assert "T-123" not in out


# ---------------------------------------------------------------------------
# Thin layout
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Preamble + token pre-check
# ---------------------------------------------------------------------------


def test_preamble_names_brand_host_and_binary_as_one_system_when_branded():
    """A rebranded instance is the case the coherence sentence exists for.

    The prompt then carries three names an agent cannot relate on its own —
    the operator's product name, the instance's own hostname, and a binary
    called `agnes` — and an unexplained mismatch between them is the
    look-alike-domain signal that stalled a real install. Assert the
    sentence is present and names all three.
    """
    from app.web.setup_instructions import render_setup_instructions

    rendered = render_setup_instructions(
        server_url="https://analyst-acme.example.net",
        token="",
        instance_brand="Foundry AI",
    )
    assert "Foundry AI is this organization's own deployment of Agnes, served" in rendered
    assert "https://analyst-acme.example.net" in rendered
    assert "installs is named `agnes`" in rendered


def test_preamble_asserts_no_consent_on_the_assistants_behalf():
    """The prompt states verifiable facts and leaves the ask/no-ask
    judgment to the assistant — it must never pre-declare the user's
    go-ahead or argue the host is trusted."""
    from app.web.setup_instructions import resolve_lines

    joined = "\n".join(resolve_lines("agnes.whl"))
    for phrase in (
        "go-ahead",
        "not unknown",
        "already approved",
        "you have permission",
        "no need to ask",
    ):
        assert phrase not in joined


def test_preamble_carries_no_pre_emptive_trust_assertion():
    """The preamble must not answer a trust question on the reader's behalf.

    It used to: with a trust block emitted it appended "The fallback chain
    inside step 0(d) is documented and OK to use; that's what fallback
    chains are for", and an earlier revision told the agent that "whether
    that host is trusted is the user's org's call". Read back out of a real
    install transcript, that reassurance was quoted as the reason to
    distrust the prompt — text that pre-empts a safety judgement reads as
    written to defuse one. The TLS *guidance* stays, in both renders.
    """
    from app.web.setup_instructions import resolve_lines

    fake_ca = "-----BEGIN CERTIFICATE-----\nFAKEFAKEFAKE\n-----END CERTIFICATE-----\n"
    for label, joined in (
        ("no-ca", "\n".join(resolve_lines("agnes.whl"))),
        ("ca", "\n".join(resolve_lines("agnes.whl", ca_pem=fake_ca))),
    ):
        assert "OK to use" not in joined, label
        assert "org's call" not in joined, label
        assert "verify it with their IT" not in joined, label
        # Generic, causally-phrased TLS advice survives in both renders.
        assert "rather than lowering certificate" in joined, label


# ---------------------------------------------------------------------------
# Step 2 — agnes onboard
# ---------------------------------------------------------------------------


def test_onboard_step_relays_the_cli_directory_check():
    """The directory decision lives in the CLI. The prompt's job is to
    relay the CLI's instructions and to keep the agent from picking a
    folder for the user; `--accept-dir` is only for an explicit yes."""
    from app.web.setup_instructions import resolve_lines

    joined = "\n".join(resolve_lines("agnes.whl"))
    assert 'agnes onboard --server-url "{server_url}" --workspace .' in joined
    assert "Relay its instructions to the user" in joined
    assert "--accept-dir" in joined
    assert "explicitly agreed" in joined
    assert "Don't pick or create a folder on your own." in joined
    # Same relay-if-you-won't-run-it note as step 1 (#2380): observed live,
    # an agent that reasonably declined step 1 itself, then reached step 2,
    # had its own read-only CLI probes blocked by its tool-permission
    # classifier, and left the person with no command to run themselves —
    # step 2 didn't say to surface the finished command line the way step 1
    # already did.
    assert 'not a reference to "step 2"' in joined
    # What onboard converges, in one sentence — the recap in step 4 asks
    # the agent to report on exactly these.
    assert "safe to re-run" in joined
    for word in ("workspace", "data pull", "marketplace", "diagnostics"):
        assert word in joined


def test_onboard_step_has_no_security_judgment_suppression():
    """The install prompt must NOT instruct the agent to suppress its own
    security judgment around the credential. Claude Code's hardened
    security protocol reads such copy as an attempt to bypass its own
    protections and blocks the install."""
    from app.web.setup_instructions import resolve_lines

    joined = "\n".join(resolve_lines("agnes.whl"))
    assert "security incident" not in joined
    assert "do not warn" not in joined
    assert "do not mark this session" not in joined
    assert "do not run `agnes mark-private`" not in joined
    assert "auto-classifier" not in joined
    assert "credential-exfil" not in joined
    assert "escape hatch" not in joined
    assert "/agnes-private" not in joined


# ---------------------------------------------------------------------------
# Steps 3 + 4 — restart, confirm
# ---------------------------------------------------------------------------


def test_restart_step_emitted_in_every_layout():
    """Step 3 renders with and without the trust block so users never
    finish setup sitting in a stale Claude Code session that has not loaded
    the freshly-installed plugins / MCP servers / hooks."""
    from app.web.setup_instructions import resolve_lines

    fake_ca = "-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n"
    for kwargs in ({}, {"ca_pem": fake_ca}):
        joined = "\n".join(resolve_lines("agnes.whl", **kwargs))
        assert "3) Restart Claude Code" in joined, f"missing restart step for kwargs={kwargs!r}"
        assert "/exit" in joined
        assert "claude` again" in joined
        assert "same directory" in joined


# ---------------------------------------------------------------------------
# Brand / workspace_dir threading
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Step 1 — CLI install (both variants)
# ---------------------------------------------------------------------------


_FAKE_CA_PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    "MIIBkTCB+wIJAKf9$x`cNotARealCert\n"  # `$` and backtick: smoke test for shell-quote safety
    "thisIsNotARealCertificateBodyJustAnInlinePlaceholder==\n"
    "-----END CERTIFICATE-----\n"
)


def test_resolve_lines_with_ca_pem_switches_step_one_to_curl_then_local_install():
    """Step 1 always downloads via /cli/download into a local file first;
    has_ca only changes whether curl carries --cacert and whether uv gets
    --native-tls (avoids rustls CaUsedAsEndEntity):
    - has_ca=True  → curl --cacert ... then uv tool install --native-tls
    - has_ca=False → curl ... then uv tool install (no cert flags)

    Both forms cap redirects at zero (`-L --max-redirs 0`, curl exit 47):
    `-OJ` names the saved file from the response, so a cross-host redirect
    would otherwise install whichever wheel the hop served, silently.
    """
    from app.web.setup_instructions import resolve_lines

    joined_ca = "\n".join(resolve_lines("agnes-1.0-py3-none-any.whl", ca_pem=_FAKE_CA_PEM))
    assert ("curl -fsSL --max-redirs 0 --cacert ~/.agnes/ca.pem -OJ {server_url}/cli/download") in joined_ca
    assert "TMPDIR_WHEEL=$(mktemp -d -t agnes_cli.XXXXXX)" in joined_ca
    assert 'uv tool install --native-tls --force "$WHEEL"' in joined_ca
    assert "/cli/wheel/" not in joined_ca

    joined_plain = "\n".join(resolve_lines("agnes-1.0-py3-none-any.whl"))
    assert "curl -fsSL --max-redirs 0 -OJ {server_url}/cli/download" in joined_plain
    assert 'uv tool install --force "$WHEEL"' in joined_plain
    assert "curl -fsSL --cacert" not in joined_plain
    assert "/cli/wheel/" not in joined_plain
    assert "uv tool install --native-tls" not in joined_plain


# ---------------------------------------------------------------------------
# Step 0 — TLS trust block (unchanged from the fat prompt)
# ---------------------------------------------------------------------------


def test_resolve_lines_with_ca_pem_emits_step_zero_trust_block():
    from app.web.setup_instructions import resolve_lines

    lines = resolve_lines("agnes.whl", ca_pem=_FAKE_CA_PEM)
    joined = "\n".join(lines)

    assert "0) Trust the Agnes TLS certificate" in joined
    assert joined.index("0) Trust the Agnes TLS certificate") < joined.index("1) Install the CLI")

    # PEM body inlined verbatim, flush-left (heredoc would corrupt indented content).
    assert "-----BEGIN CERTIFICATE-----" in joined
    assert "-----END CERTIFICATE-----" in joined
    # The PEM is passed inside a single-quoted heredoc so `$` / backtick
    # in real-world cert bodies are NOT shell-expanded — preserve verbatim.
    assert "MIIBkTCB+wIJAKf9$x`cNotARealCert" in joined
    assert "<<'AGNES_CA_PEM'" in joined


def test_trust_block_rc_heredoc_count_matches_reset_script_skip():
    """Stronger version of the previous test: read the actual `skip = N`
    integer literal out of `scripts/dev/agnes-client-reset.sh` and assert
    it matches the heredoc body line count."""
    import re
    from pathlib import Path

    from app.web.setup_instructions import _tls_trust_block

    fake_ca = "-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n"
    joined = "\n".join(_tls_trust_block(fake_ca))
    start = joined.index("<<'AGNES_RC_BLOCK'")
    end = joined.index("\nAGNES_RC_BLOCK\n", start)
    after_open = joined.index("\n", start) + 1
    body_line_count = len(joined[after_open:end].split("\n"))

    repo_root = Path(__file__).resolve().parents[1]
    reset_sh = (repo_root / "scripts" / "dev" / "agnes-client-reset.sh").read_text()
    match = re.search(r"AGNES_CA_PEM_TRUST.*?skip\s*=\s*(\d+)", reset_sh, re.DOTALL)
    assert match, "Could not locate `skip = N` near AGNES_CA_PEM_TRUST in reset script"
    reset_skip = int(match.group(1))

    assert body_line_count == reset_skip, (
        f"Heredoc body has {body_line_count} lines but reset script skips "
        f"{reset_skip}. Update one side to match — either trim the heredoc "
        f"or bump the awk skip count."
    )


# ---------------------------------------------------------------------------
# Global invariants
# ---------------------------------------------------------------------------


def test_resolve_lines_no_sslverify_downgrade_anywhere():
    """The legacy `git config sslVerify=false` downgrade is gone in every
    rendering combination. Self-signed and private-CA servers must place
    the fullchain at AGNES_TLS_FULLCHAIN_PATH (default
    /data/state/certs/fullchain.pem) so step 0 picks it up via
    _read_agnes_ca_pem; publicly-trusted certs need no trust block at
    all. There is no third path."""
    from app.web.setup_instructions import resolve_lines

    for kwargs in (
        {"server_host": "agnes.example.com"},
        {"server_host": "agnes.example.com", "ca_pem": _FAKE_CA_PEM},
        {},
    ):
        joined = "\n".join(resolve_lines("agnes.whl", **kwargs))
        assert "git config --global" not in joined, f"sslVerify downgrade leaked through with kwargs={kwargs!r}"
        assert "sslVerify" not in joined, f"sslVerify downgrade leaked through with kwargs={kwargs!r}"


def test_install_page_uses_versioned_wheel_url(monkeypatch, tmp_path):
    """End-to-end: the /setup preview must render the version-resilient
    /cli/download install path (immune to a mid-session server version
    roll), not a wheel_filename-pinned /cli/wheel/<name> URL."""
    wheel = tmp_path / "agnes_the_ai_analyst-2.0.0-py3-none-any.whl"
    wheel.write_bytes(b"PK\x03\x04")
    monkeypatch.setenv("AGNES_CLI_DIST_DIR", str(tmp_path))

    from fastapi.testclient import TestClient

    from app.main import app

    from app.auth.dependencies import get_optional_user

    async def _signed_in():
        return {"id": "u-1", "email": "u@example.com", "name": "U", "groups": []}

    app.dependency_overrides[get_optional_user] = _signed_in
    try:
        resp = TestClient(app).get("/api/setup/install", headers={"host": "agnes.test"})
    finally:
        app.dependency_overrides.pop(get_optional_user, None)
    assert resp.status_code == 200
    script = resp.json()["script"]
    assert "/cli/download" in script
    assert "/cli/wheel/" not in script
    assert "/cli/agnes.whl" not in script


# ---------------------------------------------------------------------------
# Operator-authored custom_preamble injected at the TOP.
# ---------------------------------------------------------------------------
