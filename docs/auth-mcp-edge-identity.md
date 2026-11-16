# Identity from an edge proxy on the MCP endpoint — setup + trust model

A cloud agent can reach the streamable MCP endpoint (`/api/mcp/http`) through an identity-aware edge proxy, for example Cloudflare Access with managed OAuth. The edge authenticates the caller and forwards a signed identity assertion; Agnes verifies it and runs the call as the matching, already existing, active account. Every other request to the endpoint behaves exactly as without this feature.

Everything is off until an admin sets the `features.mcp_edge_identity` switch (see [`feature-flags.md`](feature-flags.md)) and fills the `mcp_edge_identity` section of `instance.yaml` (`/admin/server-config`). Both are read on every request: no restart.

## What the edge must forward

A request header (default `Cf-Access-Jwt-Assertion`) carrying a JWT that is:

- signed with RS256; the signing keys are published at an https JWKS URL, and the token header names the key by `kid`;
- issued by the configured issuer (`iss`);
- addressed to the edge application in front of the endpoint (`aud`, a string or a list);
- carrying `exp`, `iat`, `email` and `sub`.

Optionally a request id header (default `Cf-Ray`) and a client IP header (default `Cf-Connecting-Ip`), both recorded on every audited call.

## Configuration

| Key | Meaning |
|---|---|
| `header` | Header carrying the assertion. Default `Cf-Access-Jwt-Assertion`. `Authorization`, `Proxy-Authorization` and `Cookie` are refused. |
| `request_id_header` | Header carrying the edge request id. Default `Cf-Ray`. `Authorization`, `Proxy-Authorization` and `Cookie` are refused. |
| `client_ip_header` | Header in which the edge reports the client's IP address. Default `Cf-Connecting-Ip`. A value that is not one IP address is ignored. `Authorization`, `Proxy-Authorization` and `Cookie` are refused. |
| `jwks_url` | https URL of the edge's signing keys. Private networks are refused. |
| `issuer` | Expected `iss`. |
| `audience` | Expected `aud`: the edge application. Only assertions for this audience are trusted. |
| `allowed_email_domains` | Domains an assertion's email may carry. |
| `tool_allowlist` | MCP tools the edge client may list and call. Empty serves every tool the account may use, or no tool with `features.mcp_edge_full_tools` off. |

The feature is inert until `jwks_url`, `issuer`, `audience` and `allowed_email_domains` are all set.

## Request flow

1. A request reaches `/api/mcp/http` with the assertion header. With the switch off, the section incomplete or the header absent, nothing changes.
2. An assertion whose `aud` does not contain the configured audience is not ours: the request passes through untouched and is judged by the endpoint's normal authentication.
3. Otherwise Agnes verifies it: RS256 only (`none`, HS256 and every other algorithm are refused), key chosen by `kid` from the JWKS (fetched over https with the SSRF guard and cached; a known `kid` is refetched after the five-minute cache period, an unknown `kid` after 30 seconds, one fetch at a time; requests whose key is cached never wait for a fetch; after a failed fetch the last good keys keep serving, see the security model), issuer and audience matched, `exp`, `iat`, `email` and `sub` required, 30 seconds of clock leeway. A failure answers `401 {"error": "invalid_edge_assertion"}`.
4. The email is lower-cased; its domain must be in `allowed_email_domains`; an existing account is looked up case-insensitively and must be active and a person (not a service account). Otherwise `403 {"error": "no_active_account"}`. No account is ever created.
5. Any incoming `Authorization` header is dropped and replaced by a short-lived (five minutes) token of the edge client, bound to that account. The tools run as that account, with the account's own access rights.
6. Every refusal in steps 3 and 4 writes a `login_failed` audit row (provider `mcp_edge_identity`) with a reason code, the client IP, the edge request id and, for step 4, the assertion's `sub` and its lower-cased `email` as `edge_email` (up to 320 characters), so an admin can pair the person's Agnes account with what the identity provider asserts; one row per reason and caller per minute. A refusal in step 3 never records an email, because the assertion is not verified.

## Tool profile and audit

By default (the rollout switch `features.mcp_edge_full_tools`, on since 2026-11-16) the edge client is served what any other MCP connection of that account gets: tools that change things, admin tools when the account is an admin (the minted token no longer carries the `admin_gate_closed` claim), a connected source's tools under the same grants, `mutating` included, and the connected sources' instructions. `tool_allowlist` is then the only narrowing: a list that is set serves exactly the tools on it that the account may use, an empty list every tool the account may use. Whether a write needs a person's approval is up to the agent's own client, as for any other MCP connection.

With `features.mcp_edge_full_tools` off, the edge client is served a restricted profile instead: only tools that are both in `tool_allowlist` and read-only, and that the normal tool filters show to that account, are listed and callable, and admin tools are closed regardless of the account's own role.

Either way, a call to any tool outside the profile is refused before it runs with the JSON-RPC error `-32602`, as for an unknown tool. Every call, allowed or refused, is audited with the edge subject, request id and the client IP the edge reports (`edge_client_ip`).

## Measured behaviour behind Cloudflare Access

Observed on live traffic through Cloudflare Access:

- Access forwards no `Authorization` header on the Access path; the assertion header is the only credential the request carries.
- The assertion's `iat` is the start of the Access session and can be hours old at use, while `exp` is rolling: at use it was only about 1.5 to 5 minutes ahead. An assertion is therefore usable for roughly five minutes, and a maximum-age check on `iat` would refuse legitimate traffic, so none is applied.
- `sub` is a UUID and stayed one-to-one and stable per person across days.
- `edge_client_ip` carries the public egress address of the agent provider, while the `client_ip` column holds the nearest proxy.

## Security model

- Only assertions for the configured audience are trusted; others are ignored, not rejected.
- With the switch off, the header is ignored.
- When an assertion is present, an incoming bearer token is ignored, so an assertion cannot be combined with a more powerful token.
- Accounts are matched, never created; a service account is never matched.
- The assertion is never logged or returned by Agnes.
- The assertion is a bearer credential for its remaining lifetime. Every proxy in front of Agnes must redact the assertion header (the configured `header`) from its access logs. Agnes's shipped Caddy configurations do so for `Cf-Access-Jwt-Assertion`, in the access logs and in Caddy's default logger (which writes the request headers of proxy errors); an operator who configures a different header name must redact that one too, in the shipped Caddy and in any other proxy in the chain.
- The client IP comes from a header the edge sets. Behind a chain of proxies the connection's own address is usually the nearest proxy, so the edge's header is the only place the real client appears. Anyone who can reach the endpoint without passing the edge can send that header too, so `edge_client_ip` is what the edge reported: it is audit metadata and never decides access.
- Exactly one assertion header of at most 16 KiB is accepted; a repeated or longer header is refused with `401 invalid_edge_assertion`, as is an assertion whose header carries `jku`, `x5u`, `jwk` or `x5c` or any `alg` other than RS256. Keys come only from the configured `jwks_url`.
- The key set is read over https with the SSRF guard, at most 256 KiB, and only RSA keys with a `kid` count. If a refresh fails, the last good keys keep serving for up to seven days since the last successful fetch; after that, and when nothing was ever fetched, verification fails closed.
- Saving the section with a `jwks_url` is validated: the key URL must be an absolute https URL without credentials, query or fragment and with a host name (not an IP address), the issuer an https URL without a path, the audience a plain identifier, and the key URL must answer with at least one usable RSA key, otherwise the save is refused with `422`. Saving with an empty `jwks_url` skips the fetch and leaves the feature inert.
- Only the edge holds the signing key, so a forged assertion fails verification. Keep the endpoint reachable through the proxy only if you want every caller identified by it: direct requests without an assertion keep their normal authentication.

## Example: Cloudflare Access

1. In Cloudflare Zero Trust, add a self-hosted application for the Agnes MCP URL and enable managed OAuth for it. Copy its **Application Audience (AUD) tag**.
2. Note the team domain, `https://<team>.cloudflareaccess.com`: that is the issuer, and the keys are at `https://<team>.cloudflareaccess.com/cdn-cgi/access/certs`.
3. Configure Agnes:

```yaml
features:
  mcp_edge_identity: true
mcp_edge_identity:
  jwks_url: https://<team>.cloudflareaccess.com/cdn-cgi/access/certs
  issuer: https://<team>.cloudflareaccess.com
  audience: <application AUD tag>
  allowed_email_domains: [example.com]
  tool_allowlist: [whoami]
```

4. Make sure each person or agent owner already has an active Agnes account with that email.
