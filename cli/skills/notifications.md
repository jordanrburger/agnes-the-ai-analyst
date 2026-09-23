# Notifications — How notifications work

## Architecture
1. An admin deploys a small Python script to the server (`POST /api/scripts/deploy`).
2. The scheduler's `script-runner` row calls `POST /api/scripts/run-due` and every
   due script runs server-side; its stdout is the notification text.
3. The output is delivered to the user's linked channels: the Telegram bot
   (`services/telegram_bot/`) and browser/desktop notifications over the
   `/api/notifications/ws` WebSocket.

There is no `agnes scripts …` CLI subcommand — scripts are managed over REST
with an admin PAT (`agnes auth token create`), and Telegram is linked from the
web profile page.

## Writing a script
```python
# sales_alert.py — runs on the server, prints the message to send
import duckdb

conn = duckdb.connect("/data/analytics/server.duckdb", read_only=True)
revenue = conn.execute(
    "SELECT sum(amount) FROM orders WHERE order_date = current_date"
).fetchone()[0]
print(f"Today's revenue: ${revenue:,.2f}")
```

## Deploying and running (admin)
```bash
# deploy with a schedule (grammar: 'every Nm' / 'every Nh' / 'daily HH:MM')
curl -X POST "$AGNES_SERVER/api/scripts/deploy" \
  -H "Authorization: Bearer $AGNES_TOKEN" -H "Content-Type: application/json" \
  -d "{\"name\": \"sales_alert\", \"schedule\": \"daily 08:00\", \"source\": $(jq -Rs . < sales_alert.py)}"

curl -H "Authorization: Bearer $AGNES_TOKEN" "$AGNES_SERVER/api/scripts"            # list deployed scripts
curl -X POST -H "Authorization: Bearer $AGNES_TOKEN" "$AGNES_SERVER/api/scripts/<id>/run"   # run one now
```

`POST /api/scripts/run` runs an ad-hoc `{name, source}` body once without
deploying it. All script endpoints are admin-only (`require_admin`).

## Delivery channels
- **Telegram**: open the bot, send `/start` to get a one-time code, then enter it
  on your profile page (`/me/profile`), which calls `POST /api/telegram/verify`.
  `POST /api/telegram/unlink` removes the link; `GET /api/telegram/status` shows it.
- **Browser / desktop**: automatic while a web session or the desktop app holds
  the `/api/notifications/ws` connection (gateway role; see `docs/architecture.md`).
