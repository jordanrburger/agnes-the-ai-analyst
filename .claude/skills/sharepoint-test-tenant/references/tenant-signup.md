# Signing up for the trial and day one

Source playbook: the "M365 Trial Tenant Playbook" (ST-4449, TCRD-188, teardown
TEAG-53). What follows is that playbook plus what it missed, from doing it once
end to end in September 2026.

## Before you start

An existing test tenant, `agnesdocumentingestion.onmicrosoft.com`
(`a1c68dba-2c2c-4ecb-a279-2f516c762586`, trial ending 2026-10-29), already has the
apps, the `hpc-*` corpus sites and an `agnes-test` site. Ask whether the user
needs a new tenant or only access to that one ([colleague-access.md](colleague-access.md)).

Decide with the user, before opening the browser:

| Decision | Choose |
|---|---|
| Company name (= tenant display name) | something unmistakable, e.g. `agnes document ingestion` — never "Keboola" |
| Country | an EU country (sets data residency and currency) |
| Sign-up e-mail | an address on a domain **no Microsoft tenant has verified** — see below |
| Card | a dedicated company card; the user types it |
| Admin password | generated into `SECRETS_DIR/admin.env` with `genpass.py`, never shown |

### The sign-up e-mail

Microsoft treats an address on a verified domain as a member of that tenant and
the order can land in production. Check before typing it:

```bash
curl -s "https://login.microsoftonline.com/getuserrealm.srf?login=someone@example.com&json=1" | jq '{NameSpaceType, DomainName}'
```

`"NameSpaceType": "Managed"` or `"Federated"` with the company's own domain =
refuse it (keboola.com is Managed in the production tenant, even though its mail
is Google). A personal Gmail is fine (`live.com` federation is Microsoft's own
consumer realm). The form **rejects `+` aliases** ("Input is not a valid email");
use a Gmail dot variant instead (`t.omasfejfar@gmail.com` delivers to
`tomasfejfar@gmail.com`).

## Sign-up (isolated browser)

```bash
scripts/browser.sh "https://www.microsoft.com/en-us/microsoft-365/enterprise/e3"
```

1. "Try for free" → the E3 trial page. Change `country=us` in the signup URL to
   the chosen country, or leave it and set the country in the form.
2. **Switch to the monthly plan first.** "Billing settings – update subscription
   length and billing frequency" → **1 month** (radio: `get_by_label("1 month").check(force=True)`).
   The default is a 1-year commitment (€453/user/year in CZ); monthly caps the
   damage of a missed cancellation at one month (€45). The URL's `renewalterm`
   parameter is ignored.
3. E-mail → "Set up account" → **the user enters the verification code**.
4. "Tell us about yourself": name, company, size, job title, website = No,
   untick both marketing boxes. **Phone and address: the user's choice** (they
   may give the company HQ); ask, do not invent. The Next button accepts the
   Customer Agreement: the user clicks it or explicitly tells you to.
5. Sign-in details: Microsoft proposes the username and a domain from the company
   name; the domain **cannot be renamed later** — confirm it. Password: fill both
   fields from `admin.env` inside the snippet, check `value.length > 0`, never read it back.
6. Payment: **the user** enters the card and saves. Review page: check
   quantity 1, "1-month subscription", "Total today €0.00", then **Start trial**
   (with the user's go-ahead). Note the order number.

Confirm the tenant exists from outside:
`curl -s https://login.microsoftonline.com/<domain>.onmicrosoft.com/v2.0/.well-known/openid-configuration | jq -r .issuer`
→ the GUID in the issuer is the tenant ID.

## Day one

1. **MFA.** The post-order wizard often fails with `BadRequest` on a brand-new
   tenant. Go to `https://mysignins.microsoft.com/security-info` → Add sign-in
   method → Microsoft Authenticator; the user scans the QR code with their phone.
   The admin center then asks for an MFA sign-in: the user types the code.
2. **Stop auto-renewal.** admin.cloud.microsoft → Billing → Your products →
   Microsoft 365 E3 → Edit recurring billing → *Cancel on expiration* → Save →
   **Yes** in the confirmation dialog (easy to miss; nothing changes without it).
   Verify the page now says "Expires on <date>".
3. **Domains** (Settings → Domains): only the new `.onmicrosoft.com` domain may
   be listed. Anything else means you are in the wrong tenant: stop.
4. **Break-glass admin** (needs the user's go-ahead: it creates a Global
   Administrator). Users → Add a user: username `breakglass`, untick
   "Automatically create a password", fill it from `genpass.py` output, untick
   "Require change", no licence, Optional settings → Roles → Admin center access
   → Global Administrator. The display-name field autofills from first/last name:
   select-all + delete before typing, or it concatenates. Security defaults will
   make it register MFA at first sign-in — the user should use a hardware key or a
   TOTP stored in the 1Password item, not their own phone.
5. **Calendar reminder** a few days before the trial ends, with the tenant ID,
   the order number and where to check recurring billing.
6. **Do not create** an Azure subscription or anything else unneeded: every item
   is one more blocker at teardown.
