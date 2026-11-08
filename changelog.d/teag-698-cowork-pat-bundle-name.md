### Fixed
- **The 90-day token a Cowork setup bundle creates now names its bundle.**
  `POST /api/auth/exchange-setup-token` names the token
  "Agnes Cowork (bundle a1b2c3d4)", where `a1b2c3d4` is the prefix of the
  bundle's "Agnes Cowork Setup (auto-generated)" token, so on the **API & CLI**
  settings page (`/settings/api`, under **Personal access tokens**) you can
  tell which token came from a leaked bundle and revoke it. Revoking the
  bundle's setup token (`DELETE /api/user/setup-tokens/{token_id}`) or its
  "Agnes Cowork Setup (auto-generated)" token does not revoke this token.
  Tokens created before this change keep the name "Agnes Cowork
  (auto-generated)".
