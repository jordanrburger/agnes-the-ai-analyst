### Fixed
- **Tokens minted before `POST /auth/tokens` was limited to `general` and
  `bootstrap-analyst` stop working.** A personal access token whose stored
  scope is anything but `general`, `bootstrap-analyst` or `telemetry` (for
  example a year-long `data-app-preview:<slug>` token that opened a hosted data
  app without the viewer check) is now refused with `401` on every route ("Token
  scope does not allow this request" on the REST API; the OTLP ingest answers
  `otlp_unauthorized`), and so is a person's `telemetry` token that has an
  expiry, which only `POST /auth/tokens` could mint. A token minted there
  before 2026-10-07 has no stored scope, so its `scope` claim decides: a
  `data-app-preview:<slug>` claim with no expiry or living longer than the
  30-minute preview grant, a person's `telemetry` claim with an expiry, or a
  `data-app:<slug>` claim held by anyone but that app's owner, is refused the
  same way, and any other claim on such a token keeps working as
  before, as its owner. A token, data-app viewer token, artifact reader
  credential or agent file link minted from a token whose stored scope is not
  `general`, `bootstrap-analyst` or `telemetry` is refused too. Service-account
  `telemetry` tokens keep working with or without an expiry, as do tokens from
  `POST /auth/tokens/telemetry` (`agnes telemetry enable`). The rows are not
  revoked or deleted: they stay on the tokens pages and in the audit log, and
  their owners or an admin can revoke them. Expired tokens no longer count
  toward the cap of 20 telemetry tokens, so a person whose old expiring
  telemetry tokens filled the cap can run `agnes telemetry enable` again. A
  person's never-expiring `telemetry` token named `telemetry · <device>` cannot
  be told apart from one minted on `POST /auth/tokens` by its row alone and
  keeps working; it reaches only the OTLP ingest as its owner. To find those
  minted on `POST /auth/tokens`, look in the audit log for `token.create`
  entries with `scope` `telemetry` that carry neither `replaced` nor
  `for_user_id`, and revoke the matching tokens. On a Postgres app-state
  database, this read-only query lists the tokens with a stored scope that
  the change now refuses (ids and prefixes only; not the tokens minted from
  them): `SELECT p.id, p.prefix, p.user_id, p.name, p.scopes,
  p.expires_at FROM personal_access_tokens p JOIN users u ON u.id = p.user_id
  WHERE p.revoked_at IS NULL AND (p.expires_at IS NULL OR p.expires_at >
  now()) AND p.scopes IS NOT NULL AND (p.scopes NOT IN ('general',
  'bootstrap-analyst', 'telemetry') OR (p.scopes = 'telemetry' AND
  p.expires_at IS NOT NULL AND u.kind <> 'service'))`, and this one the
  `telemetry` tokens minted on `POST /auth/tokens`, expiring ones included:
  `SELECT resource, params FROM audit_log WHERE
  action = 'token.create' AND params->>'scope' = 'telemetry' AND NOT
  params ? 'replaced' AND NOT params ? 'for_user_id'`.
  Tokens without a stored scope that are now refused show in the audit log as
  `token.create` entries with `scope` starting `data-app-preview:` or equal to
  `telemetry`; entries written since 2026-09-04 also carry `surface`.
