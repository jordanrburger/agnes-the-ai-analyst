# Directory mocks

Doc-faithful mock servers for the Microsoft Entra (Graph), Okta, Google Workspace, Workday (SOAP `Get_Workers`) and Personio (v2) directory APIs, plus a SCIM driver that plays Entra's and Okta's provisioning clients against an Agnes SCIM endpoint. They serve one invented company, Lumen Labs (`*.lumen-labs.example`): 65 people, 8 agents, a management tree with departments and sub-teams. Identifiers are cross-referenced: the employee ID (`LL-0001`) is Entra `employeeId`, Okta `employeeNumber` and Google `externalIds[type=organization]`, while each system keeps its own immutable id (Entra GUID, Okta `00u...`, Google numeric). Workday and Personio are further views of the same people: Workday `Worker_ID` is the employee ID and its WID changes on a rehire; Personio ids are numeric strings.

Credentials are fake; the mocks check only the shape of token requests. State is held in memory, so run exactly one instance.

## Run locally

```
python -m scripts.dev.directory_mocks --port 8080 --control-secret-file /path/to/secret
```

`--control-secret` is accepted too; one of the two is required. Vendors are routed by path prefix: `/entra/...`, `/okta/...`, `/google/...`, `/workday/...`, `/personio/...`. `GET /healthz` answers without a secret. Links in responses (`@odata.nextLink`, `Link: rel="next"`) carry the prefix and the request's `Host` (and `X-Forwarded-Proto`).

## Run on Cloud Run

Run the app image with the command `python -m scripts.dev.directory_mocks --port $PORT --control-secret-file /secrets/control` and plain HTTP; Cloud Run terminates TLS. Use one instance with CPU always allocated (`--min-instances=1 --max-instances=1 --no-cpu-throttling`) and mount the control secret from Secret Manager.

## Control API

All calls need the header `X-Control-Secret`.

- `POST /_control/reset` restores the world and clears all scenario state and tokens.
- `POST /_control/scenario/{name}` with an optional JSON body. `vendor` (`entra`, `okta`, `google`) limits a mode scenario to one vendor; world changes always apply to every vendor.
- `GET /_control/log` returns every request and scenario call.

## Scenarios

| Scenario | Effect | Body parameters |
|---|---|---|
| `paging` | Page size 7 (65 people, 10 pages) | `page_size` |
| `delta` | Changes one person's title, so a delta read has something to return | `person`, `title` |
| `delta_expired` | The next delta token (Entra, `410 syncStateNotFound` with `Location`) or page token (Google, `400 invalid`) is rejected once | `count` |
| `replay` | Entra repeats the previous batch of changes in the next delta read; Okta hides current changes from the next `lastUpdated` search, shows them on the one after | |
| `rate_limit` | Entra `429` + `Retry-After`; Okta `429 E0000047` + `X-Rate-Limit-*`; Google `403 userRateLimitExceeded` | `count`, `retry_after`, Google `variant`: `quota` or `429` |
| `terminate` | `disable`: Entra `accountEnabled=false`, Okta `DEPROVISIONED`, Google `suspended`. `soft_delete`: Entra `@removed` `changed`, Okta `DEPROVISIONED`, Google `archived`. `hard_delete`: Entra `@removed` `deleted`, Okta `404`, Google only with `showDeleted` | `person`, `mode` |
| `suspend` | Okta `SUSPENDED` (other vendors show the person as active) | `person` |
| `email_change` | New primary email; the old one in Entra `proxyAddresses`, Okta `secondEmail`, Google `aliases` (also usable as `userKey`) | `person` |
| `alias_manager` | Google `relations[type=manager]` carries the manager's alias email; Entra and Okta always give the manager by id | `person` |
| `unit_rename` | Renames a team (default `platform` to `Platform Engineering`) | `unit`, `name` |
| `manager_change` | Moves a person to another manager (Entra delta `manager@delta`) | `person`, `manager` |
| `bad_permission` | Entra `403 Authorization_RequestDenied`; Okta `403 E0000006`; Google `403 forbidden`, or with `stage: token` the `unauthorized_client` token error | `stage` |
| `token_expired` | The next authenticated call answers `401` and every issued token is revoked | `count` |
| `duplicate_email` | Two people share one work email (Entra `mail`, Okta `profile.email`, Google `aliases`) | `person`, `other` |

Entra delta reads follow the Microsoft Graph delta query documentation (https://learn.microsoft.com/en-us/graph/delta-query-overview and https://learn.microsoft.com/en-us/graph/api/user-delta): an incremental item carries `id` plus only the attributes that changed among the selected ones, and the manager relationship annotation `manager@delta` is an array (empty when the manager was removed). Points the vendor documentation does not settle, so the mock's shape is a best reading: the exact JSON of an Entra `manager@delta` entry, and the Google error for a rejected page token.

## Endpoints

- Entra: `POST /{tenant}/oauth2/v2.0/token`, `GET /v1.0/users/delta` (`$select`, `$skiptoken`, `$deltatoken`, including `latest`), `GET /v1.0/users` (`$filter` on `userPrincipalName` and `mail`, `$select`, `$top`), `GET /v1.0/users/{id}` (`$select`, `$expand=manager`), `GET /v1.0/users/{id}/manager`, `GET /v1.0/users/{id}/transitiveMemberOf/microsoft.graph.group`.
- Okta: `POST /oauth2/v1/token` (client credentials, `private_key_jwt`; a DPoP header is ignored and a Bearer token is returned), `GET /api/v1/users` (`search`, `filter`, `q`, `limit` up to 200, `after`, `Link` header), `GET /api/v1/users/{id}`, `GET /api/v1/users/{id}/groups`, `GET /api/v1/groups`.
- Google: `POST /token` (JWT bearer, domain-wide delegation), `GET /admin/directory/v1/users` (`customer`, `projection`, `pageToken`, `maxResults`, `showDeleted`), `GET /admin/directory/v1/users/{userKey}` (`fields`), `GET /admin/directory/v1/groups`.

## In tests

```python
from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client

mock = Mock(control_secret="x")
http = mock_client(mock, hosts={"lumen.okta.example": "okta"})
mock.scenario("paging")
```

`mock_client` returns an `httpx.Client` on an `httpx.MockTransport`. Hosts `graph.microsoft.com`, `login.microsoftonline.com`, `admin.googleapis.com` and `oauth2.googleapis.com` map to their vendors; any host containing `okta` maps to Okta.

## HR vendors, webhooks and SCIM

| Scenario | Effect | Body parameters |
|---|---|---|
| `terminate` | With `date` (`today` or `YYYY-MM-DD`) sets only the HR termination date, so Workday shows `Terminated` with a future `Termination_Date` | `person`, `date` |
| `rehire` | Workday gets a new WID for the same Worker_ID; the person is active again | `person` |
| `leave` | Workday `On_Leave=1`; Personio employment `LEAVE` | `person`, `on` |
| `future_hire` | Adds an HR-only worker whose hire date is in the future (Workday `Active=0`, Personio `ONBOARDING`); `start` moves an existing one to today | `days`, `start` |
| `org_units_off` | Personio `412` on org units | `on` |
| `scim_entra`, `scim_okta` | Replays the Entra or Okta SCIM sequence against `base_url` with the bearer `token` | `base_url`, `token`, `count` |
| `pe_webhook_events` | One signed delivery each for `person.created`, `person.updated`, `employment.updated` and `person.deleted` | `person` |
| `pe_webhook_burst` | `count` (30) `person.updated` deliveries for one person | `person`, `count` |
| `pe_webhook_duplicate` | The same body twice, the second time with a new timestamp | `person` |
| `pe_webhook_retry` | `count` (10) deliveries; a 5xx or timeout from Agnes is retried up to 6 attempts | `count` |
| `pe_webhook_bad_signature` | Signed with the wrong key | `person` |
| `pe_webhook_stale` | A timestamp `minutes` (6) old | `person`, `minutes` |
| `pe_webhook_rotation` | Rotates every subscription's secret; the signature header carries both entries | `person` |
| `pe_webhook_missed` | Changes a title without any delivery | `person`, `title` |
| `pe_webhook_effective` | `employment.started` for workers hired today, `employment.terminated` for those ending today | |
| `pe_webhook_private_url` | Registration answers `422` for every host | `on` |

The Personio subscription API (`/v2/webhooks`, signing-secret, ping, redelivery, events) is served under `/personio`. Deliveries are posted from the mock to the URL registered; set `mock.webhooks.sender` in tests. Points the vendor documentation does not settle, so the mock's shape is a best reading: the Workday SOAP fault codes and texts, the employment `start_date` field, the nesting of supervisory organizations, and the Personio `problem+json` detail texts.
