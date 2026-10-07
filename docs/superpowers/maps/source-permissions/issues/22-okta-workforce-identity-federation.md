# 22 — How does a person signed in through a non-Google IdP read BigQuery as themselves?

Type: research
Status: open
Blocked by: 08, 09

## Question

Phase 1 reads BigQuery with a delegated Google OAuth credential. A customer whose people have Google accounts federated to their IdP (Google Workspace using Okta or Entra as its SAML IdP) is covered: after a non-Google sign-in, Agnes continues into the Google connect step, and Google hands off to the IdP session without a second password. Verified 2026-10-05 for one customer's Okta tenant: `www.google.com/a/<domain>/ServiceLogin` redirects to `<tenant>.okta.com/app/google/.../sso/saml`.

A customer without Google identities grants BigQuery access to workforce-pool principals (`principal://iam.googleapis.com/locations/global/workforcePools/<pool>/subject/<sub>`, `principalSet://…/group/<group>`) instead. For them Agnes would exchange the person's IdP token at `sts.googleapis.com` (token type `id_token` or SAML assertion, audience the workforce pool provider) for a short-lived GCP access token, and keep it fresh with the IdP's refresh token (`offline_access`).

## To decide

- The credential kind: a second delegated-credential type beside Google OAuth, stored and refreshed through the same lifecycle (generation, lease, `invalid_grant` semantics).
- Where the IdP token comes from: the OIDC sign-in (`sso` provider, okta/entra presets) requesting `offline_access`, or a separate connect step.
- Identity mapping: the workforce `subject` must equal the Agnes account's stable external id (`user_external_identities`), not an email.
- What the source's audit log shows (`principalSubject` instead of `principalEmail`) and how ticket 21 links it.
- Only needed when a customer grants BigQuery to workforce-pool principals; none does today.
