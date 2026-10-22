### Fixed
- **Linking a Telegram account works again.** The code the Telegram bot sends
  is now accepted on the profile page: the bot wrote its codes and account links
  to JSON files the web app never read, so every code was refused as invalid.
  The bot and `POST /api/telegram/verify` now share the app-state tables. A code
  expires after 10 minutes, and after 5 failed attempts in 10 minutes the verify
  call answers 429 until the window passes, like the Slack link. One Telegram
  chat links to one account: linking it again moves it to the new account.
  The bot answers only in a private chat, so a group cannot act as someone's
  account. The bot now needs the Postgres app-state backend and exits at start
  without it; the Postgres compose overlay passes it `DATABASE_URL`. Anyone
  linked only through the bot's old `telegram_users.json` sends `/start` again.
