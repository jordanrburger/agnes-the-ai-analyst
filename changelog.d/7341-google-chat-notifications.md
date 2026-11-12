### Added
- **Google Chat notifications.** Behind the new `google_chat_notifications` switch (off by default), Agnes sends
  people direct messages in Google Chat as a Chat app of your organization: shares, access requests, expiry
  reminders and other notices go to the first of Telegram, Slack and Google Chat that reaches the person, and the
  personal artifact agent's important messages go there as well. Outbound only; nothing to link, a person is found
  by their account's email address in the Workspace directory. Admins store the service account key and send
  themselves a test message with `agnes admin google-chat` (set-up: `/documentation/admin-google-chat`); each
  person can turn the messages off (`/api/me/preferences/google-chat-notifications`).
