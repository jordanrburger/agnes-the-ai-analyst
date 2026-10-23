### Fixed
- **The Telegram bot starts in a container deployment.** The `telegram-bot` compose
  service exited at start because it bound a unix-socket send API under
  `/run/notify-bot/` and gave it to a `dataread` group, neither of which exists in
  the image, so the bot never answered `/start`. That send API had no caller left
  (its `notify-runner` client belonged to the old VM layout), so it is removed and
  the bot only polls Telegram. `AGNES_TELEGRAM_PHOTO_DIR` no longer has any effect.

### Internal
- The `telegram` extra no longer installs `aiohttp`.
