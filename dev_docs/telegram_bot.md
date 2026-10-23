# Telegram Notification Bot

Technical documentation for the notification engine (Phase 3, Issue #41).

> **Status note (2026-09):** written for the original Flask-era deployment. The bot service (`services/telegram_bot/`) and the `/api/telegram/verify|unlink|status` endpoints (now `app/api/telegram.py`) are current; the `webapp/`, `server/`, `services/telegram_bot/systemd/`, `docs/notifications.md` and `.github/workflows/deploy.yml` paths below no longer exist in this repo. The bot runs as the `telegram-bot` compose service (`docker compose --profile full up -d`, `python -m services.telegram_bot`). It only polls Telegram: the unix-socket send API (`/run/notify-bot/bot.sock`) and its `notify-runner` caller were removed, and Agnes sends Telegram messages through `services/telegram_bot/sender.py` directly. The architecture diagram, the notify-runner sections and the socket rows below describe the old VM layout.

## Architecture

```
┌─ Web Dashboard (Flask) ─────────────────────┐
│  "Telegram Notifications" section            │
│  POST /api/telegram/verify                   │
│  POST /api/telegram/unlink                   │
│  GET  /api/telegram/status                   │
│  Reads/writes: telegram_links, pending_codes │
└──────────────────────────────────────────────┘

┌─ Telegram Bot Service (systemd) ────────────┐
│  Telegram polling (handles /start command)   │
│  HTTP server on unix socket (send API)       │
│  Reads/writes: telegram_links, pending_codes │
└──────────────────────────────────────────────┘
        ▲ unix socket
        │ /run/notify-bot/bot.sock
┌───────┴──────────────────────────────────────┐
│  notify-runner (user crontab)                │
│  Runs ~/user/notifications/*.py               │
│  Sends results via socket to bot             │
└──────────────────────────────────────────────┘
```

## Components

### 1. Telegram Bot Service

**Source:** `services/telegram_bot/`

| File | Purpose |
|------|---------|
| `bot.py` | Main entry point - asyncio loop running Telegram polling |
| `config.py` | Configuration constants (paths, TTLs, limits) |
| `storage.py` | Pairing codes and account links in the Postgres app-state tables `pending_codes` and `telegram_links`; the attempt throttle on verify |
| `sender.py` | Telegram Bot API calls (sendMessage, sendPhoto, getUpdates) |
| `status.py` | Script listing via `notify-scripts list` helper |
| `runner.py` | Script execution via `notify-scripts run` helper |
| `dispatch.py` | WebSocket gateway dispatch for desktop app notifications |
| `__main__.py` | Allows `python -m services.telegram_bot` |

**Bot behavior (English):**
- `/start` -> generates 6-digit verification code, valid 10 minutes
- Unknown commands -> "Use /start to link your account."

**Systemd service:** `services/telegram_bot/systemd/notify-bot.service`
- User: `deploy`, Group: `data-ops`
- EnvironmentFile: `/opt/data-analyst/.env` (contains `TELEGRAM_BOT_TOKEN`)
- Restarts automatically on failure

### 2. Web Dashboard Changes

**Modified files:**

| File | Changes |
|------|---------|
| `webapp/app.py` | Added 3 API endpoints + `telegram_status` in dashboard context |
| `webapp/telegram_service.py` | New file - verify/unlink/status logic using shared JSON files |
| `webapp/templates/dashboard.html` | New "Telegram Notifications" card with verify/unlink UI |

**API endpoints:**

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/telegram/verify` | POST | Verify code, link Telegram (`{"code": "123456"}`) |
| `/api/telegram/unlink` | POST | Unlink Telegram account |
| `/api/telegram/status` | GET | Get link status (`{"linked": true, "linked_at": "..."}`) |

All endpoints require login (Google SSO).

### 3. Notify Runner

**Source:** `server/bin/notify-runner`

Installed to `/usr/local/bin/notify-runner`. Users set up their own crontab.

**What it does:**
1. Finds `~/user/notifications/*.py`
2. For each script:
   - Checks cooldown state (`~/.notifications/state/{name}.json`)
   - Runs subprocess with 60s timeout
   - Parses stdout JSON
   - If `notify: true` and cooldown OK: sends via bot socket
   - Updates cooldown state
3. Logs to `~/.notifications/logs/runner.log`

**Dependencies:** `httpx` (for unix socket HTTP client)

### 4. Example Scripts

Note: notification example scripts have been removed. This feature is planned for a future release.

## Data Storage

Pairing codes and account links live in the Postgres app-state database
(`pending_codes`: code -> chat_id, created_at; `telegram_links`: user_id ->
chat_id, linked_at; one account per chat). The bot needs the Postgres backend
(`DATABASE_URL`) and exits at start without it. A failed-attempt counter for
`POST /api/telegram/verify` lives on the coordination backend
(`telegram-pair:attempts:<user_id>`, 5 attempts per 10 minutes).

Script commands identify a user by OS username. The
bot maps it to the linked account's email with `telegram.domain_suffix`
(`alice` <-> `alice@<suffix>`); without a suffix the username is the full
email, which `runner.py` refuses, so set the suffix where scripts are used.
The bot reads it once at start from the static `instance.yaml` it can see
(`$CONFIG_DIR/instance.yaml` or `./config/instance.yaml`), not from the
admin-saved overlay, so put it there and restart the bot.

Bot service logs go to stdout (captured by Docker / journald). Tail with
`docker compose logs -f telegram-bot` (or `journalctl -u notify-bot -f` on
systemd hosts). The bot no longer writes to `/data/notifications/bot.log`.

Per-user state:
```
~/.notifications/
├── state/                     # cooldown state per script
│   └── {script_name}.json     # {"last_sent": unix_timestamp}
└── logs/
    ├── runner.log             # notify-runner log
    └── cron.log               # crontab output
```

## User Flow: Link Telegram

1. User logs in on dashboard (Google SSO)
2. Sees "Telegram Notifications" card
3. Messages `/start` to @YourBot in a private chat
4. Bot replies with 6-digit code (valid 10 min)
5. User enters code on dashboard, clicks Verify
6. Webapp claims the code from `pending_codes` and writes `telegram_links`
7. Dashboard shows "Linked" status

## Notification Script Contract

Scripts output JSON to stdout:

```json
{
  "notify": true,
  "title": "Revenue dropped 25%",
  "message": "Today: $45k | 7d avg: $60k",
  "image_path": "/tmp/chart.png",
  "cooldown": "1h"
}
```

| Field | Required | Type | Description |
|-------|----------|------|-------------|
| `notify` | yes | bool | Send notification? |
| `title` | no | string | Bold header in Telegram |
| `message` | if notify=true | string | Message body (Markdown) |
| `image_path` | no | string | Absolute path to PNG/JPG |
| `cooldown` | no | string | `30m`, `1h`, `6h`, `1d` (default: `1h`) |
| `data` | no | object | Structured data (for future use) |

## Deployment

### Files deployed by `deploy.sh`

| Source | Destination |
|--------|-------------|
| `server/bin/notify-scripts` | `/usr/local/bin/notify-scripts` |
| `server/bin/notify-runner` | `/usr/local/bin/notify-runner` |
| `services/telegram_bot/systemd/notify-bot.service` | `/etc/systemd/system/notify-bot.service` |
| `docs/notifications.md` (now `docs/archive/NOTIFICATIONS.md`) | `/data/docs/notifications.md` |

### Changes to existing deploy scripts

| File | Changes |
|------|---------|
| `server/deploy.sh` | Deploys runner, creates `/data/notifications/`, manages notify-bot service, deploys examples, includes `TELEGRAM_BOT_TOKEN` in .env |
| `server/bin/add-analyst` | Creates `~/.notifications/{state,logs}` for new users |
| `server/sudoers-deploy` | Added permissions for notify-bot service, notifications dir, examples |
| `.github/workflows/deploy.yml` | Added `TELEGRAM_BOT_TOKEN` secret to deploy env |
| `requirements.txt` | Added `httpx>=0.27.0`, `aiohttp>=3.9.0` |

### GitHub Secrets

New secret required:

| Secret | Description |
|--------|-------------|
| `TELEGRAM_BOT_TOKEN` | Bot API token from @BotFather |

### First-time setup

1. Create bot via [@BotFather](https://t.me/BotFather) on Telegram
2. Copy the bot token
3. Add `TELEGRAM_BOT_TOKEN` to GitHub repository secrets
4. Deploy (push to main or manual trigger)
5. Verify bot service is running: `sudo systemctl status notify-bot`

## Security

| Aspect | Implementation |
|--------|---------------|
| Bot token | Central, stored as GitHub Secret, deployed to server `.env` |
| User access to token | None - users communicate via unix socket only |
| Socket permissions | group `dataread`, mode `0660` (`bot.py` chowns the socket to `dataread`) |
| Script execution (crontab) | Runs under user's own account (no sudo) |
| Script execution (on-demand) | Via `notify-scripts` helper: `sudo -u <user> /usr/local/bin/notify-scripts run` -- services never access user home directories directly |
| Script timeout | 60 seconds (enforced by `notify-scripts` helper) |
| Home directory isolation | User homes are `750`, services use `notify-scripts` running as target user |
| Verification codes | Expire after 10 minutes, single-use |
| Telegram data | Stored on `/data` disk (backupable) |

## Monitoring

```bash
# Bot service status
sudo systemctl status notify-bot

# Bot logs (stdout — Docker / journald)
docker compose logs -f telegram-bot
# or on systemd hosts:
# journalctl -u notify-bot -f

# Runner logs (per user)
tail -f ~/.notifications/logs/runner.log
tail -f ~/.notifications/logs/cron.log

# Linked users
docker compose exec postgres psql -U agnes agnes -c 'SELECT user_id, chat_id, linked_at FROM telegram_links'
```

## Troubleshooting

**Bot not responding to /start:**
- Check service: `sudo systemctl status notify-bot`
- Check token: `grep TELEGRAM_BOT_TOKEN /opt/data-analyst/.env`
- Check logs: `docker compose logs --tail=50 telegram-bot` (or `journalctl -u notify-bot -n 50` on systemd hosts)

**Verification code not working:**
- Codes expire after 10 minutes
- Each `/start` invalidates previous codes for that chat
- After 5 wrong codes the user waits 10 minutes (verify answers 429)
- Check `SELECT chat_id, created_at FROM pending_codes` in the app-state database

**Runner not sending notifications:**
- Check socket exists: `ls -la /run/notify-bot/bot.sock`
- Check user is linked: `SELECT * FROM telegram_links WHERE user_id = '<id>'`
- Check cooldown: `cat ~/.notifications/state/{script_name}.json`
- Run manually: `/usr/local/bin/notify-runner`

**Permission denied on socket:**
- User must be in `dataread` group (all analysts are)
- Socket ownership: group `dataread`, mode `0660`
- Verify groups: `groups $(whoami)`
