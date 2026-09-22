# Artifacts — life situations

A click-through guide to the Artifacts feature on the local demo stack. Each situation
has a story (who needs what, and why), steps to follow, what you should see, and a
checklist of things to try, including the ones that are supposed to fail.

**Before you start**

- Run `seed.py` once (see `README.md` in the demo folder). It prints a link table,
  which also sits at the top of the published copy of this guide.
- The main app is `http://localhost:8010`. You are always signed in there as the admin
  `dev@localhost`. Artifacts are read on a separate host, `https://hub.localhost`
  (self-signed certificate: accept the browser warning once).
- **To be someone else:** open `http://localhost:8010/admin/access?lens=simulate`, pick
  the person, press **View a page as them**, then open the reader link *in the same
  window*. The reader host signs you in as that person. Use one private window per
  person, and close it to switch. Details are in `README.md`.
- **Anonymous visitor:** a fresh private window that opens the reader link directly.
- `simulate.py` changes the demo data (`bump`, `new-day`, `reset`) so you can watch
  numbers move.

**Who is who**

| Person | Groups | What the data lets them see |
|---|---|---|
| `dev@localhost` | Admin | everything; admins bypass row policies |
| `alice@example.com` | Finance | every row |
| `bob@example.com` | Sales | only his own deals (region EU) |
| `carol@example.com` | Sales | only her own deals (region NA) |
| `artifacts-demo` (service account) | Finance | every row; may serve data to Finance and Leadership only |

The `demo_sales` table has a row policy: a caller sees a row only if `rep_email` is their
own email, unless they are in Finance or Leadership.

---

## a. Finance dashboard: one shared snapshot for a team

**Story.** Alice runs the weekly finance review. She wants one dashboard that everyone
in Finance and Leadership opens and sees *the same numbers*, without each of them needing
access to the raw sales table. The numbers are computed once under a service account the
admin set up for this purpose, and stored.

**Steps**

1. Be alice, then open the Finance dashboard reader link.
2. Read the KPI cards, the revenue-by-region bars and the daily revenue line.
3. In a terminal: `simulate.py bump --region EU --pct 15`.
4. Press **Refresh** in the dashboard. Wait a few seconds.
5. Press **Refresh** again straight away.

**What you should see**

- A "Data as of ..." line with the time of the last refresh.
- After step 4 the EU bar grows by 15 % and "Data as of" moves forward (the refresh runs
  in the background, so the page redraws a moment later).
- After step 5 the button is disabled and says "Next refresh possible at ...": the
  dashboard refreshes at most once a minute.

**Checklist**

- [ ] Reload the page without pressing Refresh: the numbers and "Data as of" do not
      change. Reloading reads the stored snapshot, it does not re-run the queries.
- [ ] Refresh twice within a minute: the second one is refused (button disabled; the
      API answers `429 refresh_too_soon` with the next allowed time).
- [ ] Be bob (Sales) and open the same link: "no such publication". The dashboard is not
      shared with Sales.
- [ ] Alice and the admin see identical numbers: the snapshot is the same for every
      reader.
- [ ] `simulate.py new-day`, then Refresh: the "Data as of" date on the KPI and the
      daily line gain one day.
- [ ] `simulate.py reset` puts the data back to the seeded baseline.

## b. Sales rep view: everyone sees only their own numbers

**Story.** Bob and Carol are sales reps. The sales manager wants one link for the whole
team, but each rep may only see their own deals. Nobody maintains a copy per rep: the
queries run as the person reading, and the row policy on the sales table does the
filtering.

**Steps**

1. Be bob and open the Sales rep view.
2. Look at the "Rep" column in "My latest deals".
3. In another private window, be carol and open the same link.
4. In a third, be alice (Finance) and open it.

**What you should see**

- Bob sees only `bob@example.com` rows, all in EU. Carol sees only her own, in NA.
- Alice sees every rep and region, because the policy lets Finance see all rows.
- The first open of a fresh session may say "No data yet", then fill in by itself: the
  first read runs the queries as that reader.

**Checklist**

- [ ] Bob's totals differ from Carol's; neither sees the other's email anywhere.
- [ ] Refresh, then look at the button: it stays disabled with "Next refresh possible at
      ..." for a minute. Each reader has their own one-minute window.
- [ ] **Revoked access cuts data:** while bob has the page open, the admin opens the
      artifact page, **Share**, unticks Sales and saves. Bob presses Refresh: refused
      ("reload the document"). Bob reloads: "no such publication". Re-run `seed.py` to
      restore the sharing.
- [ ] **Deactivated user:** while carol has the page open, the admin deactivates carol
      (Admin > Users). Carol presses Refresh: refused (sign-in required). Reactivate her
      (or re-run `seed.py`).
- [ ] **Stale token after a new query version:** while bob has the page open, run
      `simulate.py requery`. Bob presses Refresh: refused ("this data token predates a
      change to the artifact's queries"). Bob reloads: works again.
- [ ] The admin (`dev@localhost`) opening it sees all rows: admins bypass row policies.

## c. Public report: readable by anyone, live data only for signed-in readers

**Story.** Marketing publishes a quarterly market update with a public link. The text is
for anyone. The live panel must never show numbers to someone who is not signed in.

**Steps**

1. In a fresh private window, open the Public report link directly (anonymous).
2. In another window, be bob and open the same link.
3. In another window, be alice and open it.

**What you should see**

- Anonymous: the static summary reads fine; the live panel says "Sign in to see the
  data", the top line says live data is for signed-in readers, and there is no Refresh
  button.
- Bob: the live panel shows revenue by region *as bob's account sees it*, so only EU.
- Alice: expected to read the report like anyone else (it is public) and see all regions.
  **Currently she gets "no such publication" (known bug):** a signed-in reader without a
  grant is refused on a public link that an anonymous visitor can read. The seed shares
  the report with Sales so that bob's path works.

**Checklist**

- [ ] Anonymous reader cannot refresh: no button, and the data API answers `403
      sign_in_required`.
- [ ] Anonymous reader sees no numbers anywhere, not even in the page source.
- [ ] Bob sees only EU in the live panel.
- [ ] Invite a guest to this report (artifact page > Invitations): the guest reads the
      text but the live panel says "Sign in to see the data". Guests never get live data.

## d. Guest review: an outside reviewer comments and proposes

**Story.** A partner's project lead reviews the draft onboarding guide. They have no
Agnes account. The owner sends a private invitation link; the partner can read, comment
on passages, and propose an edited version, which the owner then accepts or rejects.

**Steps**

1. Open the guest link the seed printed, in a fresh private window.
2. Select a sentence and add a comment.
3. Propose a new version (the reviewer suggests different text).
4. As the admin, open the artifact page: see the comment and the proposed version;
   promote or reject the proposal.

**What you should see**

- The review page opens without any sign-in.
- The comment appears for the owner, attributed to "Demo guest reviewer".
- The proposal is listed as proposed, and becomes the live version only when the owner
  promotes it.

**Checklist**

- [ ] The guest cannot promote their own proposal.
- [ ] Revoke the invitation (artifact page > Invitations): the guest link stops working.
- [ ] Turn off "may propose" on the invitation: the guest can still comment but can no
      longer propose.
- [ ] Guest cannot see data: guests never receive a live-data token (see c).
- [ ] **Known limitation:** the seed makes this artifact public. On an instance-only
      artifact the invitation does not work in a browser today: the invitation sits in
      the part of the link after `#`, which the browser never sends, so the first
      request looks anonymous and is sent to the sign-in page.

## e. Access analytics and webhook: who read it, and tell another system

**Story.** HR publishes a policy announcement and needs to know it was read. The owner
turns on reader recording (readers are told, in the reader menu) and wants a webhook so
their own tool is notified of reads, new versions, comments and proposals.

**Steps**

1. Be bob and open the announcement. Then be carol and open it.
2. As the admin, open the artifact page and look at **Readers**.
3. Webhook: follow `README.md` > Webhooks (HTTPS tunnel + `webhook_receiver.py`), re-run
   the seed with `DEMO_WEBHOOK_URL`, then read the page or add a comment.

**What you should see**

- Readers shows two readers, with the time of the last read and a count per version.
- The reader menu tells readers that reads are recorded.
- The receiver prints an `artifact.changed` event with the kind (`read`, `version`,
  `comment` or `proposal`) and "signature: valid".

**Checklist**

- [ ] Opening the page twice within 15 minutes counts once.
- [ ] An anonymous visitor would be counted as "anonymous", never by name (try it on the
      public report after enabling Record readers there).
- [ ] Without a tunnel, adding `http://host.docker.internal:8765/hook` is refused: only
      public `https` addresses are accepted (the seed shows this refusal).
- [ ] The signing secret is shown once at creation; the webhook list never shows it
      again.
- [ ] Stop the receiver and keep triggering events: after 5 failed deliveries the webhook
      switches itself off.

## f. Over-sharing guard: the service account decides who may see its numbers

**Story.** The CFO's board pack runs its data under the same service account as the
Finance dashboard. The admin approved that account to serve Finance and Leadership only.
Someone tries to share the board pack with Sales, which would hand Sales numbers they are
not cleared for.

**Steps**

1. As the admin, open the Over-sharing guard artifact page.
2. **Share** > tick Sales > Save.
3. Try switching the artifact to public.

**What you should see**

- Both changes are refused with "audience exceeded": the service account may not serve
  Sales (or the whole internet). The seed output shows the same two refusals.
- Nothing is silently narrowed: the artifact stays shared with Finance only.

**Checklist**

- [ ] Widen the account's audience (Admin > Service accounts > artifacts-demo, add
      Sales), then share again: it works. Remove Sales from the audience afterwards and
      re-run the seed.
- [ ] With Sales in the audience and the artifact shared to Sales, remove Sales from the
      audience again: a Sales reader's next data request is refused, even though the
      sharing still says Sales.
- [ ] Switching an artifact to a viewer-mode (per-reader) data mode has no audience
      check: the queries run as each reader, not as the service account.

---

## Known issues on this build (2026-09-22)

Found while building this demo and reported to the app team. The checklists above
describe the intended behaviour; until these are fixed, expect the differences below.

1. **Live data panels do not load in a browser.** The document runs in a locked-down
   sandbox, and the reader host refuses its data requests (a cross-origin check rejects
   the sandbox's "null" origin, and Refresh is refused as coming from an untrusted
   origin). Panels say "Data unavailable (Failed to fetch)". The same data is correct
   through the API: `seed.py` and `simulate.py --refresh` read and refresh it that way.
2. **A signed-in reader without a grant gets "no such publication" on a public link**
   that an anonymous visitor can read (situation c, alice).
3. **A guest invitation only works on a public artifact** in a browser (situation d).
4. **After Refresh on a shared dashboard the page cannot tell when the new snapshot has
   landed**; this demo re-reads a few times, so the numbers change a few seconds later.
