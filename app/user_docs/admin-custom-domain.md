---
title: "Admin guide: serving your instance on your own domain"
summary: How to move {{ brand }} to an address on your organization's domain, what your DNS team and your operator each do, and what changes for your users.
section: For admins
order: 40
audience: admin
---

{{ brand }} can answer on an address on your organization's own domain, for
example `agnes.example.com`, instead of the address it was set up with. That
address is then the one people see in their browser, the one in the CLI and
connector instructions, and the one every link points to.

The move takes three people, who are often different people:

- **You**, the admin, choose the name and the time.
- **Whoever runs your DNS** adds the records and leaves them in place.
- **Whoever operates the instance** switches it to the new name. If your
  instance is hosted for you, that is your hosting provider's operator. If
  your organization runs it, it is your own IT team.

Set the domain early, ideally before anyone shares an artifact or data app
link. [What changes for your users](#what-changes-for-your-users) explains
why.

## 1. Pick a dedicated name

Use a name of its own under your domain, such as `agnes.example.com` or
`ai.example.com`, never the bare domain `example.com`:

- A bare domain cannot hold the kind of record a hosted instance needs.
- Artifacts and data apps can be served from names under the instance's
  name, such as `artifacts.agnes.example.com`. Those must stay inside a name
  that belongs to {{ brand }} alone.
- Moving to another name later is the same work again, and breaks the same
  links again.

## 2. Add the DNS records

Ask your operator what the records should point at. For an instance hosted
for you, that is usually its current address, and the records are two
`CNAME`s:

```text
agnes.example.com.     CNAME  <the instance's current address>.
*.agnes.example.com.   CNAME  <the instance's current address>.
```

For an instance your organization runs, it is an `A` record to the server's
public IP address, plus the same wildcard if you use artifacts or data apps on
their own names.

The second, wildcard record is what lets artifacts and data apps get their own
names under yours without another request to your DNS team. An instance that
uses neither works without it, but adding it now saves a second round later.

Three rules keep the address working for as long as you use it:

- **DNS only, no proxy.** If your DNS provider offers a proxy or CDN mode (for
  example Cloudflare's orange cloud), keep it off for these records. The
  instance obtains its own certificate, and it cannot do that through a proxy.
- **Leave the records in place.** The certificate renews automatically every
  couple of months by checking the same records. Pointing them elsewhere, or
  switching the proxy on, breaks nothing that day, but the address stops
  working weeks later when the certificate expires.
- **Allow the certificate authorities.** If your domain has `CAA` records,
  which limit which authorities may issue certificates for it, they must allow
  both `letsencrypt.org` and `sectigo.com`. The instance uses either, and a
  renewal fails on the one your `CAA` records leave out.

Before the switch, check that the name resolves from outside your network. Both
commands must print an address, not nothing:

```bash
dig +short agnes.example.com @1.1.1.1
dig +short artifacts.agnes.example.com @1.1.1.1
```

## 3. Register the new name with your sign-in provider

If people sign in with Google, Microsoft, Keboola or another single sign-on
provider, whoever manages that provider's app registration adds a redirect
address for the new name before the switch:

| Sign-in | Redirect address to add |
|---|---|
| Google | `https://agnes.example.com/auth/google/callback` |
| Microsoft | `https://agnes.example.com/auth/microsoft/callback` |
| Keboola | `https://agnes.example.com/auth/keboola/callback` |
| Single sign-on | `https://agnes.example.com/auth/sso/callback` |

Keep the old redirect address too, so that going back stays possible. Without
the new one, every sign-in through that provider fails after the switch with a
redirect mismatch error, while sign-in by email link keeps working.

Two more for Google:

- If your domain is new to the Google client, list it among the consent
  screen's authorized domains first, or Google refuses the redirect address.
- If people [connect their own Google account](/documentation/connect-bigquery-account)
  to query BigQuery, add `https://agnes.example.com/api/source-credentials/callback`
  to the same client as well.

## 4. Switch the instance

Once the records resolve and the redirect addresses are in place, the
operator switches the instance to the new name. Send them:

- the new name, for example `agnes.example.com`;
- confirmation that both `dig` commands above print an address;
- whether your sign-in provider has the new redirect address.

On a hosted instance the switch restarts the instance on a fresh server. Your
data, settings and people stay as they are; expect a few minutes of downtime.
The old address keeps answering as a second name (see below).

The operator should switch only after the records resolve. When the instance
starts on a name that does not resolve yet, its certificate requests fail and
it waits longer between each retry, so it can take an hour or more to recover
after the records appear. Retrying by hand does not help much either: the
certificate authority allows only a few failed attempts per name per hour.

### For an operator running the instance (technical)

On a self-hosted deployment the switch is `DOMAIN=<new name>` and
`SERVER_URL=https://<new name>` (and `AGNES_BASE_URL`, if set) in the
instance's environment, followed by restarting the stack. Also set
`DOMAIN_ALIAS=<old name>`: the old address keeps answering only while it is
set. With public certificates, the default, the old name gets a certificate of
its own. On a deployment with certificates from your own certificate
authority, the old name has to be covered by your certificate, so read the
deployment guide's corporate-certificate notes before the switch. The deployment guide
in the {{ brand }} repository, under *Custom domain: when someone else holds
the DNS zone*, covers the details, including the data-app cookie scope.

## What changes for your users

- **The old address forwards.** A person who opens the old address in a
  browser sees a page saying the instance has moved, with a button to the new
  address, and is taken there after 15 seconds. It lands on the home page, not
  on the page the old link named, so ask people to update their bookmarks.
- **Everyone signs in once more.** Sign-in is kept per address, so the first
  visit to the new name asks people to sign in again.
- **Connectors keep working.** Tools connected through the
  [connector URL](/documentation/connect-your-tools) keep working on the old
  address. Ask people to reconnect them with the new URL when convenient, so
  they keep working if the old address is retired later.
- **The CLI should be pointed at the new address.** Ask people who use the
  [CLI](/documentation/cli-and-claude-code) to run
  `agnes auth login --server https://agnes.example.com --replace`, then
  `agnes init` once in each folder they set up as a workspace. Until they do,
  commands in those folders stop with a message that the workspace was set up
  for the old address.
- **Links already shared to artifacts and data apps stop working** when those
  are served on names under the old address, which is how a hosted instance
  serves them. Those links carry the address they were shared from, and the
  switch moves artifacts and data apps under the new address. The artifacts
  and apps themselves stay; only the old links break, so share them again.
  This is why setting the domain early is easier.

## Going back

Going back is the same switch in reverse: the operator removes the custom
name, and only then does your DNS team delete the records. Deleting the records
first takes the instance offline on that name. Links to artifacts and data apps
move again, so going back breaks the links shared in the meantime.

## Tips

- **Settle the name before you invite people.** The move costs nothing before
  links have been shared, and breaks them after.
- **Write down who owns the records.** Renewal depends on them for as long
  as you use the name. The person who removes them by mistake in a year's time
  is rarely the one who added them.
- **Check from outside your network.** An internal DNS server can answer for
  the name while the public internet cannot, and the certificate is checked
  from the public internet.
