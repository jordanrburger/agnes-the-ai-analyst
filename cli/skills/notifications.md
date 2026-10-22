# Notifications — How notifications work

There are two separate mechanisms, and they do not feed each other:

1. **Server-side scheduled scripts** (`/api/scripts/*`, admin-only) run Python on
   the server on a schedule and record *only the run status*. Their stdout is
   captured for the synchronous run endpoints but is **not delivered anywhere**
   — no Telegram message, no desktop notification.
2. **Notification delivery** is the Telegram bot service (`services/telegram_bot/`,
   compose service `telegram-bot`, profile `full`). It runs a *user's own*
   notification scripts on demand (via the host-side `notify-scripts` helper, as
   that user), reads the JSON they print, sends it as a Telegram message and
   publishes the same payload to the user's desktop/browser over the
   `/api/notifications/ws` WebSocket (`services/telegram_bot/dispatch.py` →
   `app.notifications.publish_notification`).

There is no `agnes scripts …` or `agnes auth telegram-link` CLI command.

## Notification inbox
Things that concern you — access requests on your artifacts, mentions, shares,
watch answers, schedules that need you — are also kept in your notification
inbox for 90 days (Postgres-backed servers only):
```bash
agnes notifications list --unread        # newest first; --limit N, --before CURSOR, --json
agnes notifications read <id>            # or: agnes notifications read --all
agnes notifications count                # needs you (new), unread updates, unread total; --json
agnes notifications seen                 # resets only the "new" count; nothing is read or handled
```
Each item has a `reason` (why you got it), a `url` (where to act) and
`target_type`/`target_id` (the record it is about). Sync completions and
Telegram script results are not kept there.

## Notification script contract (Telegram bot path)
A notification script prints one JSON object. `notify` must be `true` or the bot
reports "notify=false (no alert)" and sends nothing; `title` and `message` become
the notification, `image_path` (optional) is attached as a photo:
```python
# sales_alert.py — runs as the owning user on the server
import duckdb, json

conn = duckdb.connect("/data/analytics/server.duckdb", read_only=True)
revenue = conn.execute("SELECT sum(amount) FROM orders WHERE order_date = current_date").fetchone()[0]
print(json.dumps({"notify": True, "title": "Sales alert", "message": f"Today's revenue: ${revenue:,.2f}"}))
```
Scripts live in the owning user's `~/user/notifications/` directory on the
server (the `notify-scripts` helper lists and runs them as that user) and are
triggered from the bot's buttons; `/start` links the account, `/status` lists
the user's scripts with their run buttons.

## Linking channels
- **Telegram**: send `/start` to the bot to get a one-time code, then enter it on
  your profile page (`/settings/notifications`), which calls `POST /api/telegram/verify`.
  `POST /api/telegram/unlink` removes the link; `GET /api/telegram/status` shows it.
- **Browser / desktop**: automatic while a web session or the desktop app holds
  the `/api/notifications/ws` connection (gateway role; see `docs/architecture.md`).

## Server-side scheduled scripts (admin, no delivery)
```bash
# deploy with a schedule (grammar: 'every Nm' / 'every Nh' / 'daily HH:MM' / 'cron <expr>')
curl -X POST "$AGNES_SERVER/api/scripts/deploy" \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d "{\"name\": \"nightly_check\", \"schedule\": \"daily 08:00\", \"source\": $(jq -Rs . < nightly_check.py)}"

curl -H "Authorization: Bearer $AGNES_TOKEN" "$AGNES_SERVER/api/scripts"                    # list + last run status
curl -X POST -H "Authorization: Bearer $AGNES_TOKEN" "$AGNES_SERVER/api/scripts/<id>/run"   # run one now, returns stdout
```
The scheduler's `script-runner` row calls `POST /api/scripts/run-due`; a due
script's exit code is recorded as `success`/`failure` on the script row and
nothing else happens with its output. `POST /api/scripts/run` runs an ad-hoc
`{name, source}` once without deploying it. All script endpoints require
`require_admin`.
