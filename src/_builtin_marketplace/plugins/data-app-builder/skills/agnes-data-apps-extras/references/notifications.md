# Notifications: telling the owner or the admins from inside the app

An app can send a message to the Inbox of its owner, or of the admins, when something
happens that a person should know: a check failed, a report is ready, a payment waits for
approval, a number went out of range. Each one is an **app notification**: an item in the
Inbox that opens the app (or one of its tabs). It is not an alert, which the platform sends about a
deploy or an error. The feature sits behind the **Agent access to data apps** switch
(`agent_data_app_access`); until an admin turns it on, every route below answers
`404 agent_data_app_access_disabled`.

## When to add it

Add notifications by default when the app watches something: a monitoring page, a finance or
data-quality check, an approval queue, a KPI with a target, a long import that finishes
later. Do not add them to a plain report or a form. Ask the person what should reach them
and who it is for, and write down in the final message what the app now sends and to whom.
Two choices matter, and both go in the request:

- **Who:** `to: "owner"` (the default) goes to the app's owner. `to: "admins"` goes to every
  admin and is refused (`403 notification_admins_not_allowed`) unless an admin owns the app.
  Start with the owner; use `admins` only when the person asks for it.
- **Does it need a person?** `needs_you: true` counts it under **Needs you** on Home; the
  default `false` puts it under **Updates**. Use `true` only for what someone has to act on
  (a failed check, an approval), never for "done" or "nothing found".

## The call

The app sends it with its own token. A running app and every job run have `AGNES_URL`,
`AGNES_APP_SLUG` and `AGNES_TOKEN` in their environment:

```
PUT $AGNES_URL/api/data-apps/$AGNES_APP_SLUG/notifications/<key>
Authorization: Bearer $AGNES_TOKEN
Content-Type: application/json

{"title": "Two bank items have no match",
 "body": "Account 221, 2 lines",
 "severity": "warning",
 "to": "owner",
 "needs_you": true,
 "tab": "bank"}
```

- **`key`** (in the path): the app's own stable name for the thing: letters, digits and
  `._:-`, up to 100 characters, never two periods in a row. Derive it from the subject (`invoice-4411`,
  `bank-match-2026-11`), never from a time or a counter. Sending the same key again updates
  the same Inbox item and reopens it if it was closed, so a job that runs every hour does not
  pile up copies and a recurring problem comes back as the same item. One key goes to one audience: to change
  who gets a notice, close the key and send it again, and never send one key to two audiences at once.
- **`title`**: one line saying what is wrong, up to 200 characters ("Two bank items have no
  match"). **`body`**: the detail, up to 380. **`severity`**: `info` (default), `warning` or
  `critical`. **`tab`**: a tab id of the app to open (lowercase letters, digits, `_-`).
  Never put a secret, a token or personal data that the recipient should not see in any of
  them.
- The answer is `{app, key, to, recipients}`. `422 notification_invalid` names the field,
  `409 notifications_unsupported` means a draft, a linked app or one hosted from an external
  repository (only a hosted app sends; a person who is only a collaborator gets `403`, the
  app's own token and its jobs are accepted). Deleting the app closes its notifications.

When the problem is gone, close it so it leaves Needs you:

```
DELETE $AGNES_URL/api/data-apps/$AGNES_APP_SLUG/notifications/<key>
Authorization: Bearer $AGNES_TOKEN
```

Closing a key that was never sent, or is already closed, is not an error. The platform keeps no list
of what the app has sent, so the app decides what is still open: a job that checks the state
sends the open ones and closes the ones that cleared.

## From a background job, so it works while the app sleeps

An app that is asleep runs no code. Send from a scheduled job (`references/jobs.md`): it runs
on its schedule while the app sleeps and has the app's own token.

```json
[{"name": "notify", "command": "node notify.js", "schedule": "every 30m", "timeout_s": 300}]
```

```js
const base = `${process.env.AGNES_URL}/api/data-apps/${process.env.AGNES_APP_SLUG}/notifications`;
const headers = { authorization: `Bearer ${process.env.AGNES_TOKEN}`, 'content-type': 'application/json' };

async function send(key, note) {
  const res = await fetch(`${base}/${encodeURIComponent(key)}`, { method: 'PUT', headers, body: JSON.stringify(note) });
  if (!res.ok) throw new Error(`notify ${key}: ${res.status} ${await res.text()}`);
}
async function close(key) {
  const res = await fetch(`${base}/${encodeURIComponent(key)}`, { method: 'DELETE', headers });
  if (!res.ok) throw new Error(`close ${key}: ${res.status} ${await res.text()}`);
}
```

Decide in the job what to send. If the check is clean, send nothing or close the earlier
key; if it fails, `send` it with `needs_you: true`. Print a short last line ("sent 2, closed
1"), which becomes the run's summary, and exit non-zero when a call fails. A run started from
a draft cannot send (a draft has no jobs). The web process may call the same route right after
its own rules run, with the same token, so a change shows up without waiting for the job.

## Trying it and doing it for the person

- `data_app_notify(slug, key, title, body, severity, to, tab, needs_you)` /
  `agnes app notifications send <slug> <key> --title "..." [--needs-you] [--to admins]` sends
  one by hand, for a test or a one-off. `data_app_notification_close(slug, key)` /
  `agnes app notifications close <slug> <key>` closes it.
- Everything the app can do here has a tool, so do it yourself instead of sending the person
  to a page. After wiring the job, run it once (`data_app_job_run`) and check that the Inbox
  item appears before reporting the app as done.
