"""`agnes admin connection` — manage named source connections.

CLI counterpart to the ``/api/admin/source-connections`` surface.
Each subcommand maps 1:1 to one HTTP endpoint:

  - ``list``    → ``GET /api/admin/source-connections``
  - ``add``     → ``POST /api/admin/source-connections`` + ``PUT /{id}/secret``
  - ``specs``   → local: what each source type's ``config`` needs
  - ``rename``  → ``PUT /api/admin/source-connections/{id}`` (``{name}`` only)
  - ``mode``    → ``PUT /api/admin/source-connections/{id}`` (BigQuery ``config.enforcement_mode``)
  - ``remove``  → ``DELETE /api/admin/source-connections/{id}``
  - ``test``    → ``POST /api/admin/source-connections/{id}/test``
  - ``secret``  → ``PUT /{id}/secret`` (or ``DELETE /{id}/secret?kind=``
                  with ``--remove``); ``--kind storage|master|passphrase``
                  selects which vault secret (``master`` = semantic-layer
                  owner token, ``passphrase`` = a Snowflake key-pair private
                  key's passphrase)

``add`` covers every source type that has a spec in
``src/connection_specs.py``, not just Keboola: ``--config '<json>'`` (or
``--config-file``) carries the type's own shape. Keboola keeps its
``--stack-url`` shorthand, which is simply how the keboola config gets
built. The generic flag is what keeps a NEW connector additive: it registers
a spec and the CLI covers it with no per-type flag churn, which is the
REST × CLI parity row in CONTRIBUTING.md's sync map (#2438).

``add``'s ``--token`` is REMOVED (see :func:`add_connection`): a secret on
argv is readable by every process on the host, which the security playbook
bans. ``--token-env NAME`` / ``--token-file PATH`` put only the name or the
path there, and ``secret`` reads from a hidden prompt.
"""

from __future__ import annotations

import json
import os

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.lib.user_input import read_user_text_or_stdin
from src.connection_specs import (
    connection_source_types,
    connection_spec,
    validate_connection_config,
)

admin_connection_app = typer.Typer(help="Admin: named source-connection CRUD")


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict) and detail.get("reason"):
        from cli.error_render import render_error

        typer.echo(render_error(resp.status_code, body), err=True)
        raise typer.Exit(1)
    if isinstance(detail, str):
        msg = detail
    elif isinstance(detail, dict):
        # A structured detail carries the human line in `message` and the raw
        # upstream text in `upstream` (see `_preflight_error` server-side).
        # Dumping the whole object put the wire text back in the reader's
        # face — with the sentence buried in escaped JSON — which is the one
        # thing the shape exists to avoid. Same reader as the admin page's
        # `detailMessage()`.
        msg = detail.get("message") or detail.get("error") or json.dumps(detail)
    elif detail is not None:
        msg = json.dumps(detail)
    else:
        msg = resp.text or f"HTTP {resp.status_code}"
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


@admin_connection_app.command("list")
def list_connections(
    source_type: str | None = typer.Option(None, "--source-type", help="Filter by source type (e.g. keboola)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List named source connections."""
    params = {}
    if source_type:
        params["source_type"] = source_type
    resp = api_get("/api/admin/source-connections", params=params or None)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No connections.")
        return
    name_w = max(len("NAME"), max(len(r.get("name", "")) for r in rows))
    type_w = max(len("TYPE"), max(len(r.get("source_type", "")) for r in rows))
    typer.echo(f"{'ID':<26}  {'NAME':<{name_w}}  {'TYPE':<{type_w}}  DEFAULT  STACK URL")
    for r in rows:
        cfg = r.get("config") or {}
        url = cfg.get("stack_url", "") if isinstance(cfg, dict) else ""
        default = "yes" if r.get("is_default") else ""
        typer.echo(
            f"{r['id']:<26}  {r.get('name', ''):<{name_w}}  {r.get('source_type', ''):<{type_w}}  {default:<7}  {url}"
        )


def _spec_help(source_type: str) -> str:
    """The multi-line "here is what this type needs" block, used both by
    ``specs`` and by every local ``add`` rejection — one wording, so a failed
    add and a deliberate lookup never disagree."""
    try:
        spec = connection_spec(source_type)
    except ValueError:
        known = ", ".join(connection_source_types())
        return f"  unknown source type {source_type!r} — known types: {known}"
    lines = []

    def _fields(label: str, keys) -> None:
        if not keys:
            return
        lines.append(f"  {label}:")
        for key in keys:
            hint = spec.hints.get(key)
            lines.append(f"    {key}" + (f" — {hint}" if hint else ""))

    _fields("required", spec.required)
    _fields("optional", spec.optional)
    if spec.secret_help:
        lines.append(f"  credential: {spec.secret_help}")
    return "\n".join(lines)


def _resolve_add_config(
    source_type: str,
    config: str | None,
    config_file: str | None,
    stack_url: str | None,
) -> dict:
    """Build and locally pre-validate the ``config`` an ``add`` will POST.

    Pre-validating with the server's OWN validator (``connection_spec``) is
    the point: without it the only feedback on a missing key was the server's
    one-line 400, which names the first missing key and nothing else. The
    server still validates — this never replaces that — it just means a typo
    costs no round-trip and the error can print the whole shape.
    """
    # Presence, not truthiness: `--config "" --config-file x.json` passed both
    # flags, and truthiness let the empty one through and silently read the
    # file instead of refusing (Copilot on #2438's PR). An empty --config on
    # its own then falls through to the JSON parser, which names it.
    if config is not None and config_file is not None:
        typer.echo("Error: pass --config or --config-file, not both", err=True)
        raise typer.Exit(1)
    raw = config
    if config_file:
        try:
            raw = read_user_text_or_stdin(config_file)
        except OSError as exc:
            typer.echo(f"Error: could not read {config_file}: {exc}", err=True)
            raise typer.Exit(1) from exc
    if raw is not None:
        if stack_url:
            typer.echo("Error: --stack-url is the keboola shorthand; it cannot be combined with --config", err=True)
            raise typer.Exit(1)
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            typer.echo(f"Error: --config is not valid JSON: {exc}", err=True)
            raise typer.Exit(1) from exc
        if not isinstance(parsed, dict):
            typer.echo("Error: --config must be a JSON object", err=True)
            raise typer.Exit(1)
        cfg = parsed
    elif stack_url:
        cfg = {"stack_url": stack_url}
    elif source_type == "sharepoint":
        cfg = {}
    else:
        typer.echo(
            f"Error: {source_type} connection config is required — pass --config '<json>' "
            "or --config-file <path>"
            + ("  (keboola: --stack-url is the shorthand)" if source_type == "keboola" else ""),
            err=True,
        )
        typer.echo(_spec_help(source_type), err=True)
        raise typer.Exit(1)

    if source_type == "sharepoint" and not cfg:
        return cfg
    try:
        # `validate_connection_config`, not `spec.validate` — the former also
        # refuses a credential VALUE in `config` (see `reject_secret_values`),
        # and calling the inner validator directly quietly opted this command
        # out of it, which is exactly the surface that needed it: a `--config`
        # carrying a password puts it on argv AND persists it in the clear
        # (Copilot on #2438's PR). One entry point, so the CLI and the admin
        # API cannot enforce different rules.
        return validate_connection_config(source_type, cfg)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        typer.echo(_spec_help(source_type), err=True)
        raise typer.Exit(1) from exc


def _strip_terminal_newline(raw: str) -> str:
    """A file's contents as the credential it holds.

    Only the terminal line ending comes off — that is an artifact of writing
    the file, not part of the value. A full ``.strip()`` is NOT safe here
    even for the ``storage`` slot: it holds a Keboola token or a Databricks
    PAT, yes, but also a SharePoint PEM and a Snowflake PASSWORD, and a
    password's leading or trailing space is data. Trimming it stored a
    different credential than the operator supplied and the connection
    failed its first query with nothing pointing at the cause (Devin Review
    on #2438's PR).

    The alternative Devin suggested — resolve the source type and its
    ``auth_type`` first, and normalize per mode — puts per-connector logic
    back in this command, which is exactly what the generic ``--config``
    shape exists to avoid, and it would still have to guess for a type whose
    slot can hold either kind. "The file contains exactly the credential" is
    one rule, correct for every type, and it is the contract a caller can
    actually satisfy.
    """
    return raw.removesuffix("\n").removesuffix("\r")


def _warn_if_unreachable_without_default(source_type: str, default: bool) -> None:
    """Say when a freshly-created row will never be consulted.

    ``connectors/{snowflake,databricks,bigquery}`` resolve their settings
    with a bare ``resolve_source_connection(type)``, i.e. the DEFAULT row —
    so a non-default row of those types is registered, listed, and ignored,
    and reporting plain success for it is reporting success for a connection
    that cannot serve a query (Devin Review on #2438's PR). A warning rather
    than a refusal: pre-creating a row and promoting it later is a legitimate
    thing to do, and `--default` is right there.
    """
    if default:
        return
    try:
        if not connection_spec(source_type).resolver_uses_default_only:
            return
    except ValueError:
        return
    typer.echo(
        f"Warning: {source_type} resolves its settings from the DEFAULT connection, and this one is not it "
        "— it will be listed but never consulted.",
        err=True,
    )
    typer.echo("  Pass --default to make it the one this instance uses.", err=True)


def _read_add_credential(token_file: str | None, token_env: str | None) -> str | None:
    """The storage credential for ``add``, from a file or a named env var.

    Never from argv — that is the whole point (security playbook §7). The
    PATH or the variable NAME is on argv; the value is read here.
    """
    if token_env is not None:
        if not token_env.strip():
            typer.echo("Error: --token-env needs a variable NAME", err=True)
            raise typer.Exit(1)
        # VERBATIM. An environment variable holds exactly what the operator
        # set — there is no trailing-newline artifact to clean up, so any
        # surrounding whitespace was meant (a Snowflake password may contain
        # it). Only the emptiness check normalizes, and only to decide
        # whether the variable was set at all.
        value = os.environ.get(token_env, "")
        if not value.strip():
            typer.echo(f"Error: ${token_env} is unset or empty", err=True)
            raise typer.Exit(1)
        return value
    if token_file is None:
        return None
    try:
        raw = read_user_text_or_stdin(token_file)
    except OSError as exc:
        typer.echo(f"Error: could not read {token_file}: {exc}", err=True)
        raise typer.Exit(1) from exc
    value = _strip_terminal_newline(raw)
    if not value.strip():
        typer.echo(f"Error: {token_file} is empty", err=True)
        raise typer.Exit(1)
    return value


@admin_connection_app.command("specs")
def list_specs(
    source_type: str | None = typer.Option(None, "--source-type", help="Show only this source type"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show what each source type's --config needs.

    Read straight off the specs the
    admin API validates against (``src/connection_specs.py``) — so a new
    connector documents itself here the moment it registers one."""
    types = connection_source_types() if source_type is None else (source_type,)
    if as_json:
        out = {}
        for name in types:
            try:
                spec = connection_spec(name)
            except ValueError as exc:
                typer.echo(f"Error: {exc}", err=True)
                raise typer.Exit(1) from exc
            out[name] = {
                "required": list(spec.required),
                "optional": list(spec.optional),
                "hints": dict(spec.hints),
                "credential": spec.secret_help,
            }
        typer.echo(json.dumps(out, indent=2))
        return
    if source_type is not None and source_type not in connection_source_types():
        typer.echo(f"Error: unknown source_type: {source_type!r}", err=True)
        typer.echo(f"Known types: {', '.join(connection_source_types())}", err=True)
        raise typer.Exit(1)
    for name in types:
        typer.echo(name)
        typer.echo(_spec_help(name))


@admin_connection_app.command("add")
def add_connection(
    name: str = typer.Option(..., "--name", help="Human-readable name"),
    source_type: str = typer.Option(
        "keboola", "--source-type", help="Source type (see `agnes admin connection specs`)"
    ),
    config: str | None = typer.Option(
        None,
        "--config",
        help="Connection config as a JSON object — the shape this source type's spec requires "
        "(`agnes admin connection specs --source-type <type>`)",
    ),
    config_file: str | None = typer.Option(
        None, "--config-file", help="Read the JSON config from this file ('-' = stdin)"
    ),
    stack_url: str | None = typer.Option(
        None, "--stack-url", help="Keboola shorthand for --config '{\"stack_url\": ...}'"
    ),
    token_file: str | None = typer.Option(
        None,
        "--token-file",
        help="Read the connection's storage credential from this file ('-' = stdin) "
        "and store it. The PATH is on argv; the secret never is",
    ),
    token_env: str | None = typer.Option(
        None,
        "--token-env",
        help="NAME of an environment variable holding the connection's storage "
        "credential (e.g. --token-env KBC_TOKEN). The NAME is on argv; the value never is",
    ),
    token: str | None = typer.Option(
        None,
        "--token",
        hidden=True,
        help="Removed — a secret on argv is readable by every process on the host",
    ),
    default: bool = typer.Option(False, "--default/--no-default", help="Set as default connection"),
    confirm_widen: bool = typer.Option(
        False,
        "--confirm-widen",
        help="Apply even when BigQuery tables would stop reading as each person and read as the service identity",
    ),
):
    """Add a named source connection of any supported source type.

    The config comes from ``--config '<json>'`` (or ``--config-file``), which
    is the one shape that works for every current and future source type;
    ``--stack-url`` stays as Keboola's shorthand. It is pre-validated
    locally against the same spec the admin API runs, so a missing key names
    the whole shape instead of costing a round-trip for one sentence.

    The credential is optional here and never travels on argv.
    ``--token-file`` reads it from a file (``-`` = stdin) and ``--token-env``
    from a named environment variable; omit both and
    ``agnes admin connection secret <id>`` takes it from a hidden prompt
    afterwards, which is what the closing line points at.

    ``--token`` itself is **removed**: it put the value in
    ``/proc/<pid>/cmdline`` and the shell history, which the security
    playbook bans outright ("Passwords for a CLI: read from env or
    ``typer.prompt(hide_input=True)``, never a ``typer.Option``" —
    ``.claude/skills/agnes-conventions/references/security.md`` §7, and Devin
    Review on #2438's PR, CWE-214). It stays declared but hidden so a script
    still passing it fails with that sentence instead of an unknown-option
    error that does not say what to do.
    """
    if token is not None:
        typer.echo(
            "Error: --token is removed — a secret on argv is readable by every process "
            "on the host (`ps`, /proc/<pid>/cmdline, shell history, CI logs).",
            err=True,
        )
        typer.echo("  --token-env <NAME>   read it from that environment variable", err=True)
        typer.echo("  --token-file <PATH>  read it from that file ('-' = stdin)", err=True)
        typer.echo("  …or omit it and run `agnes admin connection secret <id>` (hidden prompt).", err=True)
        raise typer.Exit(1)
    if token_file is not None and token_env is not None:
        typer.echo("Error: pass --token-file or --token-env, not both", err=True)
        raise typer.Exit(1)
    if config_file == "-" and token_file == "-":
        # Both flags advertise "-" for stdin, but a process has one
        # undelimited input stream: the config read consumes all of it and
        # the credential read then finds nothing, so the connection was
        # never created and the error blamed an empty "-" (Devin Review on
        # #2438's PR). Refused up front rather than given a stream
        # delimiter, which neither a JSON config nor a PEM can carry
        # unambiguously.
        typer.echo(
            "Error: --config-file and --token-file cannot both read stdin — a process has only one input stream.",
            err=True,
        )
        typer.echo("  Put one of them in a real file, or pass the credential as --token-env <NAME>.", err=True)
        raise typer.Exit(1)
    resolved = _resolve_add_config(source_type, config, config_file, stack_url)
    credential = _read_add_credential(token_file, token_env)
    if credential and not connection_spec(source_type).uses_connection_secret:
        # Refusing beats a false success: the admin API does not type-restrict
        # `kind="storage"`, so this write would be accepted, badge the
        # connection as having a credential, and authenticate nothing — the
        # source reads an instance-wide credential instead (Devin Review on
        # #2438's PR).
        typer.echo(
            f"Error: a {source_type} connection has no credential of its own — "
            "--token-env/--token-file would store a secret nothing reads.",
            err=True,
        )
        typer.echo(f"  {connection_spec(source_type).secret_help}", err=True)
        raise typer.Exit(1)
    payload = {
        "name": name,
        "source_type": source_type,
        "config": resolved,
        "is_default": default,
    }
    if confirm_widen:
        payload["confirm_widen"] = True
    resp = api_post("/api/admin/source-connections", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    conn_id = body.get("id")
    typer.echo(f"Created connection id={conn_id}")

    if credential:
        secret_resp = api_put(
            f"/api/admin/source-connections/{conn_id}/secret",
            json={"value": credential},
        )
        if secret_resp.status_code not in (200, 204):
            # The row is already created — the API has no endpoint that does
            # both in one call, so this cannot be atomic (Devin Review on
            # #2438's PR). What it can be is RECOVERABLE: the connection is
            # left in the same credential-less state that omitting the
            # credential produces, which is supported and named below, so
            # say the id and the one command that finishes the job rather
            # than reporting a bare secret error the reader has to map back
            # to a half-built connection. Printed before `_fail` because
            # that exits.
            typer.echo(
                f"Connection {conn_id} was created; storing its credential failed. "
                f"Finish it with `agnes admin connection secret {conn_id}`, "
                f"or remove it with `agnes admin connection remove {conn_id}`.",
                err=True,
            )
            _fail(secret_resp)
        typer.echo(f"Credential stored in vault for connection {conn_id}")
        _warn_if_unreachable_without_default(source_type, default)
        return
    # A connection with no credential registers fine and cannot query
    # anything — say so, and say what to run, rather than reporting success
    # for a half-built connection.
    spec = connection_spec(source_type)
    lead = (
        "No credential stored yet — this connection cannot reach the source until one is."
        if spec.uses_connection_secret
        # This type authenticates instance-wide, so there is nothing to store
        # ON the connection and "not stored yet" would be the wrong sentence.
        else f"A {source_type} connection carries no credential of its own."
    )
    typer.echo(lead + (f"\n  {spec.secret_help.replace('<id>', str(conn_id))}" if spec.secret_help else ""))
    _warn_if_unreachable_without_default(source_type, default)


@admin_connection_app.command("rename")
def rename_connection(
    connection_id: str = typer.Argument(..., help="Connection id"),
    name: str = typer.Argument(..., help="New name"),
):
    """Rename a named source connection.

    The CLI counterpart to the source card's overflow menu ``Rename…`` item.

    Sends only ``{"name": ...}``: the update endpoint carries forward
    everything else — config, confirmed scopes, extraction schedule state —
    when the request omits those keys, so a rename never touches them.
    ``409`` when the name is already taken by a different connection.
    """
    resp = api_put(f"/api/admin/source-connections/{connection_id}", json={"name": name})
    if resp.status_code != 200:
        _fail(resp)
    saved = resp.json().get("name", name)
    if saved == name:
        typer.echo(f"Renamed connection {connection_id} to {saved!r}")
    else:
        typer.echo(f"Connection {connection_id} is now named {saved!r}")


@admin_connection_app.command("mode")
def set_connection_mode(
    connection_id: str = typer.Argument(..., help="Connection id"),
    mode: str = typer.Argument(..., help="service | passthrough"),
    confirm_widen: bool = typer.Option(
        False,
        "--confirm-widen",
        help="Apply even when BigQuery tables would stop reading as each person and read as the service identity",
    ),
):
    """Set how reads through a BigQuery connection are authorized.

    ``service`` reads as the connection's service identity; ``passthrough``
    reads as each user's own Google credential and keeps no server-side copy.
    Tables follow their connection unless they carry their own override
    (``agnes admin update-table <id> --enforcement-mode``). Refused with 409
    while an affected table is materialized or the DuckLake catalog is a
    DuckDB file, and when tables would move from passthrough to service
    unless ``--confirm-widen`` is given. Only the mode is sent; the rest of
    the connection's configuration is left as stored.
    """
    normalized = mode.strip().lower()
    if normalized not in ("service", "passthrough"):
        typer.echo("Error: mode must be 'service' or 'passthrough'", err=True)
        raise typer.Exit(2)
    payload: dict = {"enforcement_mode": normalized}
    if confirm_widen:
        payload["confirm_widen"] = True
    resp = api_put(f"/api/admin/source-connections/{connection_id}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Connection {connection_id} now reads BigQuery as: {resp.json().get('enforcement_mode', normalized)}")


@admin_connection_app.command("remove")
def remove_connection(
    connection_id: str = typer.Argument(..., help="Connection id"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
    confirm_widen: bool = typer.Option(
        False,
        "--confirm-widen",
        help="Apply even when BigQuery tables would stop reading as each person and read as the service identity",
    ),
):
    """Remove a named source connection."""
    if not yes:
        confirm = typer.confirm(f"Delete connection {connection_id}?")
        if not confirm:
            raise typer.Abort()
    if confirm_widen:
        resp = api_delete(f"/api/admin/source-connections/{connection_id}", params={"confirm_widen": "true"})
    else:
        resp = api_delete(f"/api/admin/source-connections/{connection_id}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Deleted connection {connection_id}")


@admin_connection_app.command("secret")
def set_secret(
    connection_id: str = typer.Argument(..., help="Connection id"),
    kind: str = typer.Option(
        "storage",
        "--kind",
        help="storage | master | passphrase (master = Keboola semantic-layer owner token; "
        "passphrase = a Snowflake key-pair private key's passphrase, stored per connection)",
    ),
    remove: bool = typer.Option(False, "--remove", help="Clear the secret instead of setting it"),
    from_file: str | None = typer.Option(
        None,
        "--from-file",
        help="Read the secret from this file ('-' = stdin) — for multiline values "
        "like a SharePoint cert+key PEM that cannot travel through the prompt",
    ),
):
    """Set or clear a connection's vault secret.

    The value is read from a
    hidden prompt, or — for multiline material like a combined cert+key
    PEM — from a file via ``--from-file`` (the path is argv, the secret
    never is).

    ``--kind passphrase`` (Snowflake only) stores the passphrase that
    decrypts this connection's key-pair private key. Per connection, not per
    instance: it used to be the one instance-global
    ``SNOWFLAKE_PRIVATE_KEY_PASSPHRASE`` secret, so a second key-pair
    connection overwrote the first one's passphrase (#2438)."""
    if kind not in ("storage", "master", "passphrase"):
        typer.echo("Error: --kind must be storage, master or passphrase", err=True)
        raise typer.Exit(1)
    if remove:
        if from_file:
            typer.echo("Error: --remove clears the secret; it cannot be combined with --from-file", err=True)
            raise typer.Exit(1)
        resp = api_delete(f"/api/admin/source-connections/{connection_id}/secret", params={"kind": kind})
        if resp.status_code not in (200, 204):
            _fail(resp)
        typer.echo(f"Cleared {kind} secret for {connection_id}")
        return
    if from_file:
        try:
            raw = read_user_text_or_stdin(from_file)
        except OSError as exc:
            typer.echo(f"Error: could not read {from_file}: {exc}", err=True)
            raise typer.Exit(1) from exc
        # One rule for every kind: only the file's terminal line ending
        # comes off. A passphrase is an exact byte sequence and so is a
        # Snowflake password, so a leading or trailing SPACE is part of the
        # credential — `.strip()` silently stored a different one and the
        # key or the login then failed with nothing pointing at the cause
        # (Devin Review on #2438's PR, both rounds). This used to full-trim
        # everything except a passphrase, on the reasoning that a token or a
        # PEM has no significant surrounding whitespace; true for those, but
        # the `storage` slot also holds passwords, so the exception was the
        # wrong shape.
        token = _strip_terminal_newline(raw)
        if not token.strip() and kind != "passphrase":
            typer.echo(f"Error: {from_file} is empty", err=True)
            raise typer.Exit(1)
    else:
        token = typer.prompt(
            "Passphrase" if kind == "passphrase" else "Token",
            hide_input=True,
            # An empty passphrase is a real value for this kind — "this
            # connection's key is not encrypted" — so the prompt must accept
            # a bare Enter instead of re-asking. Every other kind keeps the
            # default (non-empty required).
            default="" if kind == "passphrase" else None,
            show_default=False,
        )
    resp = api_put(f"/api/admin/source-connections/{connection_id}/secret", json={"value": token, "kind": kind})
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Stored {kind} secret for {connection_id}")
    if kind == "storage":
        # Same false-success trap `add --token` refuses outright, but this
        # command takes an id rather than a source type, so the type comes
        # from the row — and a warning, not a refusal: the write is already
        # accepted today and a script may well be doing it.
        _warn_if_type_ignores_its_connection_secret(connection_id)


def _warn_if_type_ignores_its_connection_secret(connection_id: str) -> None:
    """Say so when the row's source type never reads its own vault slot.

    Best-effort and never fatal: the secret is already stored by the time
    this runs, so a failed lookup must not turn a successful write into an
    error. Silent when the type does use the slot, or when the row cannot be
    read at all.
    """
    try:
        resp = api_get(f"/api/admin/source-connections/{connection_id}")
        if resp.status_code != 200:
            return
        spec = connection_spec(str((resp.json() or {}).get("source_type") or ""))
    except Exception:
        return
    if spec.uses_connection_secret:
        return
    typer.echo(
        f"Warning: a {spec.source_type} connection has no credential of its own — nothing reads this slot.",
        err=True,
    )
    if spec.secret_help:
        typer.echo(f"  {spec.secret_help}", err=True)


@admin_connection_app.command("chat-tools")
def chat_tools(
    connection_id: str = typer.Argument(..., help="Connection id"),
    disable: bool = typer.Option(False, "--disable", help="Remove the derived MCP source instead"),
):
    """Expose a Keboola project's own MCP tools to the chat agent.

    Derives an MCP source from the connection and copies its storage token
    into the MCP vault. Rotating that token propagates to the copy on its own
    — storing a new secret on the connection updates both — so this does not
    have to be re-run for a rotation.

    The derived source lands with no tool grants — grant its tools under
    ``/admin/mcp-sources`` (each tool's Grants page) before analysts see
    anything; ``agnes admin grant`` works on resource grants and cannot
    touch MCP tool grants.
    """
    if disable:
        resp = api_delete(f"/api/admin/source-connections/{connection_id}/chat-tools")
        if resp.status_code not in (200, 204):
            _fail(resp)
        typer.echo(f"Chat tools disabled for {connection_id}")
        return
    resp = api_post(f"/api/admin/source-connections/{connection_id}/chat-tools", json={})
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json() if resp.content else {}
    count = body.get("tools_registered", 0)
    typer.echo(
        f"Chat tools enabled for {connection_id}: {count} tools registered (MCP source {body.get('source_id', '?')})"
    )
    # Registering is not granting, and MCP tool grants are their own surface —
    # `agnes admin grant` works on resource grants and cannot touch these.
    # (Devin Review on the original PR; the Introspect step it used to name is
    # gone now that enabling registers the tools itself.)
    typer.echo(
        "Registered is not reachable — grant them under /admin/mcp-sources, "
        "on each tool's Grants page, before analysts see anything."
    )
    # A `mutating` tool is refused for every non-admin by the passthrough
    # policy gate, grant or no grant — and a tool the upstream does not
    # annotate as read-only is recorded as mutating. Without this line, an
    # upstream that annotates nothing makes the grant advice above a false
    # promise. (Devin Review on this PR, fifth round.)
    admin_only = body.get("tools_admin_only") or 0
    if admin_only:
        scope = "All" if admin_only == count else f"{admin_only} of {count}"
        typer.echo(
            f"{scope} registered tools are recorded as mutating (no read-only annotation "
            "upstream is not a claim of safety) and stay unreachable for the group until "
            "an admin opts each one in: `agnes admin mcp tool grant <tool_id> --group <g> "
            "--allow-mutating`. Review any that are actually read-only under /admin/mcp-sources."
        )


@admin_connection_app.command("test")
def test_connection(
    connection_id: str = typer.Argument(..., help="Connection id"),
):
    """Test connectivity for a named source connection."""
    resp = api_post(f"/api/admin/source-connections/{connection_id}/test", json={})
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    if body.get("ok"):
        project = body.get("project_name", "")
        detail = body.get("detail", "")
        typer.echo(f"OK — project: {project}" if project else f"OK — {detail}" if detail else "OK")
    else:
        # `detail` is the fallback the "unsupported source type" answer uses
        # (the endpoint has no `error` to give for a probe it never ran) —
        # same precedence the admin page's own renderer applies, so the two
        # surfaces print the same sentence.
        reason = body.get("error") or body.get("detail") or "unknown error"
        typer.echo(f"FAILED — {reason}", err=True)
        raise typer.Exit(1)
