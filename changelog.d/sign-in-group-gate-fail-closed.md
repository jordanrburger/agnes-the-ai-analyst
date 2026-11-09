### Fixed
- **Google and Microsoft sign-in no longer admit a new person whose group
  membership could not be confirmed.** With `AGNES_GOOGLE_GROUP_PREFIX` set (or
  `AGNES_MICROSOFT_GROUP_PREFIX` with Entra group sync on), a sign-in where the
  group check got no answer or an empty list used to create the account and
  sign the person in. A first sign-in is now refused —
  `group_check_unavailable` / `microsoft_group_check_unavailable` when the
  provider could not be asked, `not_in_allowed_group` /
  `microsoft_not_in_allowed_group` for an empty list — and no account is
  created. During a Google outage an existing member still signs in on a
  stored snapshot that holds a group under the current prefix and is at most 7
  days old; while Microsoft Graph cannot be asked, every Microsoft sign-in is
  refused. While a group prefix is set, the email magic link creates no new
  accounts.
- **Google sign-in requires a verified email address, and with
  `auth.allowed_domain` set, an account of an allowed Workspace domain.** An
  unverified address gets `google_email_unverified`; a personal Google account
  registered on a company address (no `hd` claim) gets `domain_not_allowed`.
