# Giving a colleague access

Two separate things, often both wanted:

1. **A user account** to browse the sites in a browser.
2. **Their own app registration** so their Agnes instance can crawl, revocable
   without touching anyone else's.

Look the colleague up in Slack (`slack_search_users`) for their name and e-mail.

## User account

A **member** account in the test tenant (`first.last@<tenant>.onmicrosoft.com`),
not a B2B guest of their company address: a guest ties their production identity
to the test tenant and makes them switch tenants in every portal. Ask the user if
unsure.

Generate the initial password into a file (`genpass.py SECRETS_DIR/<name>.env
M365_<NAME>_INITIAL_PASSWORD 20`), then create the user through Graph with a token
from `m365 util accesstoken get --resource https://graph.microsoft.com --new`,
reading the password from that file inside Python — never on argv:

- `POST /users` with `usageLocation` set (required for a licence) and
  `passwordProfile.forceChangePasswordNextSignIn: true`
- `POST /users/{id}/assignLicense` with the E3 `skuId` from `m365 entra license list`
  (the call can time out and still succeed: check `/users/{id}/licenseDetails`)
- `POST /groups/{groupId}/members/$ref` for each site they should see
  (`hpc-*` sites are private groups; being in `agnes-test` shows only that one)

The password goes to them **outside Slack**. The user decides how (they copy it
from the file with `grep … | cut -d= -f2- | wl-copy`); do not ask the colleague
for a personal e-mail unless the user wants that.

## Their own app

```bash
m365 entra app add --name sp-crawler-<name> \
  --apisApplication 'https://graph.microsoft.com/Sites.Read.All' --grantAdminConsent
```

No certificate yet. DM them (the user's go-ahead for the text first) the tenant
ID, the new client ID, and:

```
openssl req -x509 -newkey rsa:2048 -sha256 -days 365 -nodes \
  -keyout sp-crawler-<name>.key -out sp-crawler-<name>.crt -subj "/CN=sp-crawler-<name>"
cat sp-crawler-<name>.crt sp-crawler-<name>.key > sp-crawler-<name>.pem
```

"Send me only the `.crt`." People reply with an SSH public key or ask what that
means — point them back at the message. When the `.crt` arrives (a Slack file:
`slack_read_file`), save it and:

```bash
TENANT_ID=… scripts/attach-cert.sh <client-id> sp-crawler-<name>.crt
```

It refuses a file containing a private key, attaches the certificate, and reads
the thumbprint back from the app. Reply with the thumbprint, the connect values
(tenant ID, client ID, auth = certificate, upload their `.pem`) and a token check
they can run themselves (MSAL `acquire_token_for_client` with their key, then
`GET /sites/<host>:/sites/agnes-test` → 200). If that works and Agnes does not,
the problem is on the Agnes side.

Record the colleague's UPN, app ID and thumbprint in `SECRETS_DIR/tenant.md`.
