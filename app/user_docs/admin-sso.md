---
title: "Admin guide: company sign-on (SSO)"
summary: How to let people sign in to {{ brand }} with your company's own login (Microsoft Entra, Okta or another OpenID Connect provider), what to ask your identity provider's admin for, and how to test it before anyone sees the button.
section: For admins
order: 21
audience: admin
---

Company sign-on adds a **Continue with …** button to the {{ brand }} login
page. People click it, sign in with their usual company account, and land in
{{ brand }} without a separate password. You set it up yourself on
[Instance settings](/admin/server-config/access), in the **Company sign-on
(SSO)** card. Nothing needs a restart, and you can test it before anyone sees
the button.

It works with three kinds of identity provider:

- **Microsoft Entra** (Microsoft 365, Azure AD)
- **Okta**
- **Other (OpenID Connect)**, for any other provider that speaks OpenID Connect

Not sure which one your company uses? A company whose email runs on Microsoft
365 almost always uses Microsoft Entra.

## Who does what

Setting it up takes two people: you, as a {{ brand }} admin, and your
company's identity provider admin (often IT). You can be both.

1. **You** open the **Company sign-on (SSO)** card, pick the identity
   provider, and send its admin the **Redirect address**, **App type** and
   **Scopes** the card shows.
2. **Your identity provider admin** registers an app for {{ brand }} and
   sends you back its IDs and a client secret.
3. **You** fill them in, test, and switch sign-in on.

## What to ask your identity provider admin

Send them the values the card shows under the provider you picked. The
redirect address looks like `{{ server_url }}/auth/sso/callback`. For
Microsoft Entra, ask them to:

- Register a **Web** app with that redirect address and the scopes
  `openid email profile`.
- On the app's Enterprise Application, set **Assignment required?** to
  **Yes** and assign the people or groups who should get into {{ brand }}.
  Without it, anyone in your directory can authenticate.
- **Grant admin consent** for the organization once, so people do not see a
  consent prompt or get refused at their first sign-in.

Ask them to send you back:

- **Directory (tenant) ID** for Entra, or the **Issuer URL** for Okta and
  other providers.
- **Application (client) ID.**
- **Client secret**, and the date it expires.
- **The email domains** your people sign in with.

The client secret is a password. Do not send it over chat or email: let the
identity provider admin type it into the card, or pass it in a password
manager. Put its expiry date in your calendar. When it expires, sign-in stops
working until a new secret is saved.

## Set it up

On [Instance settings](/admin/server-config/access), in the **Company sign-on
(SSO)** card:

1. Pick the **Identity provider**.
2. Fill in the **Directory (tenant) ID** or **Issuer URL**, the
   **Application (client) ID**, the **Sign-in button label** (the login page
   shows it as *Continue with …*), and **Email domains this login is trusted
   for**.
3. Save the **Client secret**.
4. Click **Test settings**. It checks that {{ brand }} reaches your identity
   provider and that the secret is stored.
5. Click **Try a real sign-in** and sign in with a company account. It shows
   the email address the provider sends, whether its domain is allowed, and
   which {{ brand }} account the sign-in would use. It does not create an
   account or sign anyone in.
6. Click **Offer sign-in on the login page**. The button appears at once.

**Switch sign-in off** removes the button again and keeps the settings.

## Which email domains to allow

Only people whose email ends in a domain on this list can sign in this way,
so list your company's own domains only. The domain is the one your identity
provider actually sends, which is not always your public one: a Microsoft
directory without its own domain sends addresses like
`name@yourcompany.onmicrosoft.com`. **Try a real sign-in** shows the address,
so run it before you settle the list.

## What changes for your people

- People who already have a {{ brand }} account with the same email keep it:
  their first company sign-in links to that account. Someone signing in for
  the first time gets a new account.
- While company sign-on is on, addresses on the allowed domains can no longer
  sign in with a password or an email link. They are sent to company sign-on
  instead, so a person your identity provider removes loses access to
  {{ brand }} too. Switching sign-in off opens those ways again.
- Other ways to sign in, such as Google or Microsoft, are not changed. If one
  of them also lets your domains in, it stays a way in.

## Tips

- If the button does not appear after you switch sign-in on, the instance may
  limit which ways to sign in it offers (**How people sign in** on
  [Instance settings](/admin/server-config/access)). Ask whoever runs
  {{ brand }} to add company sign-on there.
- If the card says it **can't be set up yet**, the server has no place to
  store the client secret. Ask whoever runs {{ brand }}.
- To see how your people currently sign in, and who is an admin, read
  [Admin guide: people, groups and access](/documentation/admin-access).
