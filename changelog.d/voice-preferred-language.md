### Added

- **Preferred language for calls.** A person can choose Czech or English (or leave it unset) under **Phone numbers** on `/me/profile`, or through `GET/PUT /api/me/preferences/language`. The phone-number verification call is read in that language (Czech uses a Czech voice; unset stays English), and a voice call with an agent uses it unless the agent's owner pinned a language, ahead of the browser language and the `+420` rule. Postgres-only.
