# Issue reporting

A user reports a problem from inside the product — from the rail's Help menu
or the CLI — with the page, version and browser attached and an optional
screenshot; they follow it on `/me/issues`, and an admin answers and resolves
it from `/admin/issues` or the CLI.

## Sub-features

- `issue-report-web` files a report from the `Report a problem` dialog.
- `issue-report-cli` files a report with `agnes issue report`.
- `issue-mine` lists the reporter's own reports.
- `issue-admin` lists every report, replies and resolves.

## How to get to it (user POV)

- Rail → `Help` → `Report a problem`; `My reports` in the same menu opens
  `/me/issues`.
- `/admin/issues` (Admin → Content → Issue reports).
- `agnes issue report|list|show|comment`, `agnes admin issue list|show|reply|resolve`.

## Driving it with the browser pane and cli

Preconditions:

- `doctor: OK`.
- The `issue_reports` switch is off by default and hides the menu entry and
  both pages. Turn it on as an admin: `curl -X POST
  http://127.0.0.1:9100/api/admin/server-config -H 'Content-Type: application/json'
  -d '{"sections":{"features":{"issue_reports_enabled":true}}}'` answers
  `"sections_effect":{"features":"live"}`; no restart.

- **Open the dialog.** Navigate to `http://127.0.0.1:9100/chat`, click
  `generic "Help"` (the rail's `Help` button, a menu trigger), then
  `generic "Report a problem"` (a `menuitem` in menu `Help and support`).
  The dialog `heading "Report a problem"` lists `Attached automatically`
  with the path, version and browser, and
  `checkbox "Include a screenshot of this page"` checked.
- **Report.** Click `textbox "One line: what is wrong"`, type `Verify probe
  report`; click `textbox "What were you doing, what did you expect, what
  happened instead?"`, type a body; click `button "Report"`. The dialog
  closes and a status reads `Reported as #1 — you'll hear back.`
- **Read back.** `cli issue list` shows `#1 … open … Verify probe report`;
  `curl http://127.0.0.1:9100/api/issues/1` holds `source_surface: web`,
  `page_url`, `context_json` and `screenshot_path`. Side effect:
  `<run dir>/state/data/issues/<issue id>/screenshot.png`.
- **CLI report.** `cli issue report "CLI verify report" -m "From the CLI" --url /library`
  prints `Filed #2 (…)`.
- **Admin.** `cli admin issue list` lists both; `cli admin issue reply 1
  "Thanks, looking into it."` prints `Reply added to #1`; `cli admin issue
  resolve 1 --note "Fixed in verify run"` prints `Resolved: #1 by
  dev@localhost`. `cli issue show 1` reads `#1 · resolved` with one comment.
- **Pages.** `http://127.0.0.1:9100/me/issues` lists
  `link "CLI verify report"`; `http://127.0.0.1:9100/admin/issues` lists `#2`
  under `Open`, and after clicking `radio "Resolved"`, `link "Verify probe
  report"`.
- **List limits.** On the same instance, send `?limit=0` and `?limit=-1` to
  `/api/issues/mine`, `/api/issues/shared`, `/api/issues/assigned`, and
  `/api/admin/issues`. Each returns 422 for `limit`. Pass `--limit 0` and
  `--limit -1` to `cli issue list`, `cli issue shared`, `cli issue assigned`,
  and `cli admin issue list`. Each exits with usage error code 2.

## Gotchas

- Both pages open on open reports only; a resolved report shows after
  switching to `Resolved` or `All`.
- The reporter and the admin are the same `dev@localhost` here, so an
  admin's reply is labeled `[reporter]` (`author_kind: reporter`). The
  admin-to-reporter conversation between two people cannot be driven locally.
- `/admin/issues` shows a `waiting for a tracker` notice: the external
  support mirror is not configured, which is the expected local state.
- The dialog's hidden `Couldn't send` fallback text is always in the DOM;
  read the status toast, not the dialog text, for the outcome.
