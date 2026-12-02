# Listing the MCP server in the community registry

`server.json` at the repo root is the registry listing for this server. It is
published to the [community MCP Registry](https://modelcontextprotocol.io/registry),
which clients read to offer a browsable server list — VS Code's MCP browser
today, other IDEs as they adopt it.

## Why the URL has a variable in it

Agnes is self-hosted: every deployment answers on its own hostname, so there is
no single canonical URL to list. The registry schema handles this directly —
the `remotes[].url` is a **template**, and `remotes[].variables` declares what
the reader has to supply:

```json
"url": "https://{instance_host}/api/mcp/http",
"variables": {
  "instance_host": {
    "description": "Hostname of your Agnes instance, e.g. agnes.example.com",
    "isRequired": true
  }
}
```

Someone installing from the registry is prompted for their own host. One
listing therefore serves every deployment, and no instance is named in it.

This is worth stating because the two vendor connector directories work the
other way round: both Anthropic's and OpenAI's assume one canonical URL per
listing, and the self-hosted shape is the hard part of those submissions. Here
it is a first-class feature.

Authentication needs no manifest field. Clients discover OAuth 2.1 + PKCE from
the `WWW-Authenticate` header on a 401 (RFC 9728), which the server already
serves — see `app/auth/mcp_oauth.py`.

## Publishing

Publishing is **immediate and unreviewed** — there is no approval step between
running the command and the entry appearing. Treat it as a release action.

**This now happens automatically.** `.github/workflows/tag-release.yml` runs a
`publish-mcp-registry` job after the tag + Release are created and verified,
authenticated via `mcp-publisher login github-oidc` (a GitHub Actions OIDC
token, no stored secret — the registry trusts it because the workflow runs in
`keboola/agnes-the-ai-analyst`, which is what proves the `io.github.keboola`
namespace). It is a separate job (`continue-on-error: true`, its own narrowly
scoped `id-token: write`) so a failure there can never fail the tag/Release
job itself, because the registry listing is a discoverability nicety, not
something a release should block on. "Already published" for a version that
went out before (versions are immutable, see below) is treated as success and
logged quietly; any other failure — a bad download, a checksum mismatch, a
login failure, or a genuine publish rejection — is reported with `::error::`
and a `$GITHUB_STEP_SUMMARY` line, so it is visible on the run even though the
job stays green. Re-running the workflow for a tag whose version is already
live is expected to no-op every time after the first.

To publish manually (recovering from a run where the automated step never
executed, or publishing a version that predates this automation):

```bash
brew install mcp-publisher          # or the release tarball

mcp-publisher login github          # device flow; grants io.github.<org>/*
mcp-publisher publish               # reads ./server.json
```

The GitHub login proves ownership of the `io.github.<org>` namespace, which is
why the listing name is `io.github.keboola/agnes`. A domain-based namespace
(`com.example/*`) is also possible, via a DNS TXT record or a
`/.well-known/mcp-registry-auth` file, if the listing should ever be published
under the product domain instead.

### After publishing

- **Versions are immutable.** An update means publishing a new `version`.
  Keep it in step with `pyproject.toml`.
- **Unpublishing is possible but not a delete.** `mcp-publisher status` can
  move an entry to `deleted` (hidden from listings, still retrievable with
  `include_deleted=true`) or `deprecated`.
- **`github.com/mcp` is a separate, manual gate.** Publishing to the community
  registry does not put the server in GitHub's own curated registry; that
  requires emailing GitHub to request inclusion.

## Editing the manifest

`tests/test_mcp_registry_manifest.py` guards the constraints that otherwise
only surface at publish time. The one that bites is the **100-character cap on
`description`** — short enough that an ordinary rewrite walks past it. The
tests also fail if the URL stops being a template, since a hard-coded hostname
would point every reader at one company's instance.

---

## Which AI clients can connect (CON-5)

The connector picker at `/home#connect` (`/me/ai-connector` and the
older `/me/mcp` / `/me/cowork` aliases 302-redirect there) lists only clients
that can complete an OAuth handshake against a *third-party, self-hosted* MCP
server on their own. Gemini and Microsoft Copilot were removed from it in June 2026 for
failing that bar. Re-checked August 2026 — the picture has moved, but not
enough to put either back:

| Client | Can it connect? | Why it is / is not in the picker |
|---|---|---|
| Claude (Desktop, web, Code) | Yes | Listed |
| ChatGPT | Yes | Listed |
| Cursor, VS Code / GitHub Copilot | Yes | Listed |
| **Gemini app (Spark)** | Yes, with DCR | **Not listed** — needs a Gemini Spark entitlement, a *personal* Google account (explicitly unavailable on Workspace accounts), and is US-only. An enterprise reader following it would hit a wall none of the copy could usefully warn them about. |
| **Gemini Enterprise** | Yes, admin-registered | **Not listed**: OAuth 2.0 + optional PKCE and **no** dynamic client registration of its own — a *team administrator* adds a custom MCP server data store and supplies a client id/secret by hand. Agnes needs no static-client feature for that: the administrator registers once through Agnes's own DCR endpoint with `https://vertexaisearch.cloud.google.com/oauth-redirect` (already on the built-in allowlist) and `client_secret_basic` (Gemini's default token auth), and gets a client id and a non-expiring secret. Verified November 2026 against a dev instance: registration, consent, the redirect to that callback, the Basic-auth code exchange without `client_id` in the body, refresh, MCP tool calls and revocation. The Gemini Enterprise UI itself was not exercised. Google recommends at most 100 enabled actions per data store, far fewer than Agnes exposes. Steps for users: the *Gemini Enterprise* section of `app/user_docs/connect-your-tools.md`. |
| **Copilot Studio** | Yes, with DCR | A *maker* adds the server to an agent's Tools; it is an agent-building surface, not an end-user chat client, and access rides Power Platform DLP policy. |
| **Microsoft 365 Copilot** | Yes, with DCR | **Not listed**: a tenant admin registers the server once as a custom federated connector in the Microsoft 365 admin center, then each user signs in on first use. Microsoft authenticates at the token endpoint with HTTP Basic, and the instance's redirect allowlist needs `https://teams.microsoft.com/api/platform/v1.0/oAuthRedirect`. First proven against a pilot instance in November 2026. |

So: nothing in the UI changed. The distinction that decides it is **self-service
versus admin-gated** — a picker entry promises "paste your URL and go", and
only the first four keep that promise. Gemini Enterprise and Copilot Studio are
real integration paths for an operator who wants them, which is why they are
written down here rather than dropped.
