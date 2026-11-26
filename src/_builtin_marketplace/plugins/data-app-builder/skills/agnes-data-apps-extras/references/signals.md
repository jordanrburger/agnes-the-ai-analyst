# Signals: telling people what needs them

A **signal** is something the app found that a person has to act on: a check
that failed, a payment waiting for approval, a number out of range. Each open
signal is one item in the person's Inbox, counted under **Needs you** on Home,
and it opens the app (or one of its tabs). When the app stops reporting it,
the item is resolved. It is not an alert (a message to the owner about a
deploy or an error). The feature sits behind the **Agent access to data apps**
switch (`agent_data_app_access`); until an admin turns it on, every route
below answers `404 agent_data_app_access_disabled`.

## When to add them

Add signals by default when the app watches something: a monitoring page, a
finance or data-quality check, an approval queue, a KPI with a target. Do not
add them to a plain report or a form. Ask the person which findings need
someone to act and which are only information; publish only the first kind,
because every signal lands in Needs you.

## 1. Declare the kinds, in `agnes-config/views.json`

```json
{
  "signals": {
    "kinds": [
      {"kind": "month-end", "label": "Month-end findings", "description": "Checks that failed for the open month."},
      {"kind": "cash", "label": "Cash warnings"}
    ]
  }
}
```

- `kind`: `[a-z][a-z0-9_-]{0,63}`, unique; `label` and `description` are what
  people see when they choose which kinds reach them. At most 20 kinds.
- Group by what a person would want to switch off together (a check family, a
  team), not one kind per rule. Each person chooses their own kinds; the app's
  owner gets every kind until they choose.
- `signals` may also be a plain list of kinds. A tab named in a signal must be
  declared under `tabs`.
- Agnes reads the file at the deployed version. A file it cannot use answers
  `422` with the reason when the signals are read or published, so run
  `agnes app signals list <slug>` after the deploy and fix what it says.

## 2. Report what is open: a scheduled job

An app that is asleep runs no code, so a signal that only the web process
reports goes stale. Report from a job (`references/jobs.md`): it runs on its
schedule while the app is asleep and has the app's own token.

```json
[{"name": "signals", "command": "node report-signals.js", "schedule": "every 30m", "timeout_s": 300}]
```

The job computes what is open and sends **all** of it, every time:

```
PUT $AGNES_URL/api/data-apps/$AGNES_APP_SLUG/signals
Authorization: Bearer $AGNES_TOKEN
{"signals": [
  {"id": "invoice-4411", "kind": "month-end", "title": "Two bank items have no match",
   "body": "Account 221, 2 lines", "severity": "warning", "tab": "bank"}
]}
```

- It is a full snapshot: a signal missing from the list is resolved, so the
  job must never send a partial list (when the computation fails, exit
  non-zero and send nothing). Sending the same list again changes nothing.
- `id`: the app's own stable id for the thing (up to 100 characters from
  letters, digits and `._:/-`). The same id keeps the same Inbox item, so
  derive it from the subject (the document number), never from a time or a
  counter. `title` up to 200 characters, written as what is wrong ("Two bank
  items have no match"); `body` up to 500 for the detail; `severity` is `info`,
  `warning` (default) or `critical`; `tab` is a declared tab id. At most 200
  signals per call.
- The answer is `{app, open, added, changed, resolved}`; print it as the
  run's last line. `422 signal_kind_unknown` lists the declared kinds,
  `409 signals_not_declared` means the kinds are not in `views.json` yet, and
  `409 signals_unsupported` means a draft or linked app (only a deployed hosted
  app reports).
- The web process may also call the same route right after its own rules run,
  so a change shows up without waiting for the job. Both use `AGNES_TOKEN`.
- A draft has no jobs and no signals; only the deployed app reports.

## 3. Optional: let Agnes ask the app

Declare a read-only action that returns the open signals and name it as the
source, so **Refresh** on the app's page (and `agnes app signals refresh <slug>`)
can ask for them now:

```json
{
  "actions": [{"name": "list-signals", "description": "What needs a person right now.",
               "method": "POST", "path": "/api/signals/open", "read_only": true}],
  "identity_headers": {"x-user-email": "{email}"},
  "signals": {"source": "list-signals", "kinds": [ ... ]}
}
```

The action answers `{"signals": [...]}` in the shape above. It runs as the
app's owner and needs the app running (a sleeping one is woken). Header names
starting `x-agnes` are refused for `identity_headers`.

## Checking and what people do

- `data_app_signals(slug)` / `agnes app signals list <slug>`: the kinds, who
  follows what, the open signals and when the app last reported.
- `data_app_signals_publish(slug, signals)` / `agnes app signals publish <slug>
  --file signals.json`: publish by hand, for a test or a one-off. It replaces
  the open set like the job does.
- `data_app_signals_refresh(slug)` / `agnes app signals refresh <slug>` asks the
  app for its open signals now through the `source` action (section 3).
- Each person switches kinds on or off in the **Signals** section of the app's
  page, with `agnes app signals follow`, or by asking you: call
  `data_app_signals_follow(slug, kinds)` (`null` for every kind, `[]` for none).
  It sets the choice of the person you act for, nothing else; the owner follows
  everything by default. Never switch kinds on or off for someone else.
- Everything the Signals section does has a tool, so do it yourself instead of
  sending the person to the page.
- The Inbox panel opens the app on the `tab` of the signal, so give a signal a
  tab where the person can act on it.
