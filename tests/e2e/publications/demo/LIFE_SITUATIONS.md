# Artifacts — life situations

A step-by-step test script for the Artifacts feature on the local demo stack. Every step says
what to do and what you should see. Tick the ☐ as you go. If something does not match, note
the step number (for example "B.6") and what you saw instead.

The whole script takes 60–90 minutes. After part 0 the parts are independent: do them in any
order.

Every demo artifact opens with a light-blue **Demo note** box above the document. It says what
the artifact demonstrates, who should open it and what to try. It is not part of the
document, and it is never an error message.

> In the published copy of this guide (the artifact "Artifacts — life situations") every
> link below is a real link to your stack. In the file `LIFE_SITUATIONS.md` they appear as
> `{{...}}` placeholders, which the seed fills in.

---

## 0. Before you start (10 minutes)

### Check the stack is running

Open a terminal. Every command in this guide uses full paths, so it does not matter which
folder you are in. Copy each command whole.

```bash
docker ps --format '{{.Names}} {{.Status}}' | grep publications
```

| # | Do | You should see | |
|---|---|---|---|
| 0.1 | Run the command above | Four lines. `publications-app-1` and `publications-postgres-1` say `(healthy)`. | ☐ |

### Seed the demo

Run this at the start of every test session. It is safe to run again and again: it creates
nothing twice, and it puts sharing, settings, users and the service account back to
their starting state. It does **not** change the sales numbers (use
`simulate.py reset` for that, see A.10), and it never deletes an artifact.

```bash
/Users/padak/github/agnes-the-ai-analyst/.venv/bin/python /Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/agnes-doc-services-integration-6e2d56/tests/e2e/publications/demo/seed.py
```

| # | Do | You should see | |
|---|---|---|---|
| 0.2 | Run the seed | About 20–60 seconds of `- ...` lines, then a **Summary** table with a page link and a reader link per artifact. | ☐ |
| 0.3 | Read the lines above the Summary | "Situation F: the seed tried the two changes the audience rule must refuse (expected)" followed by two `409` lines. That is correct: see part F. A line under "e." saying the SSRF guard refused a local URL is also correct: see part E. | ☐ |

### Accept the reader host's certificate (once)

Artifacts are read on a separate address, `https://hub.localhost`, which uses a local test
certificate. Chrome does not trust it the first time.

| # | Do | You should see | |
|---|---|---|---|
| 0.4 | Open https://hub.localhost/llms.txt | A warning "Your connection is not private". | ☐ |
| 0.5 | Click **Advanced**, then **Proceed to hub.localhost (unsafe)** | A plain-text page starting with `# Agnes Artifacts`. | ☐ |

Without this step, the side-by-side comparison in part 2 shows broken frames and reader links
show a warning.

### Get a webhook address (for part E)

| # | Do | You should see | |
|---|---|---|---|
| 0.6 | Open https://webhook.site in a new tab and keep it open | The page creates your own address, for example `https://webhook.site/3cfb80a3-…`. Free, no sign-up. | ☐ |

### 0.7 How to "view as" another person

On `http://localhost:8010` you are always signed in as the admin, `dev@localhost`. To see what
someone else sees, use **view as**:

1. Open a **new private (incognito) window** (⇧⌘N in Chrome). One window per person.
2. Go to http://localhost:8010/admin/access
3. Click the **By person** tab at the top.
4. In **Search people…** type the name (`bob`, `carol` or `alice`) and click the person.
5. Click the blue **View a page as them →** button.
6. A yellow bar appears at the top: **Viewing as bob@example.com** — "Read-only — nothing you do
   here can change anything."
7. In the **same window**, open the artifact's reader link (`https://hub.localhost/p/…`). The
   reader host signs you in as that person, read-only, for 30 minutes.
8. To stop: click **Exit view-as** in the yellow bar, or just close the window. To switch
   person, close the window and start again at step 1.

In view-as you can read and see live data. You cannot comment or refresh a "same
data for everyone" dashboard: those answer `view_as_read_only`, which is correct. Do those
things as yourself (the admin, in a normal window).

**An anonymous visitor** is a fresh private window where you open the reader link directly,
without steps 2–6.

### Who is who

| Person | Group | What they may see in the sales data |
|---|---|---|
| you, `dev@localhost` | Admin | everything; admins bypass row policies |
| Alice, `alice@example.com` | Finance | every row |
| Bob, `bob@example.com` | Sales | only his own deals (region EU) |
| Carol, `carol@example.com` | Sales | only her own deals (region NA) |
| technical account `artifacts-demo` | Finance | every row; the admin allowed it to serve artifact data to **Finance and Leadership only** |

The sales table (`demo_sales`) has a row policy: a reader sees a row only if `rep_email` is
their own email, unless they are in Finance or Leadership.

### Your links

| Artifact | Artifact page (in Agnes) | Reader link |
|---|---|---|
| This guide | {{GUIDE_PAGE}} | {{GUIDE_READER}} |
| A. Finance dashboard | {{A_PAGE}} | {{A_READER}} |
| B. Sales rep view | {{B_PAGE}} | {{B_READER}} |
| C. Public report | {{C_PAGE}} | {{C_READER}} |
| D. Review with comments | {{D_PAGE}} | review page: {{D_REVIEW}} |
| E. Access analytics + webhook | {{E_PAGE}} | {{E_READER}} |
| F. Over-sharing guard | {{F_PAGE}} | {{F_READER}} |

The **artifact page** is where the owner manages the artifact (versions, people & access, settings,
data, analytics, webhooks). The **reader link** is what readers open.

---

## 1. The artifact list

Open http://localhost:8010/artifacts as the admin.

| # | Do | You should see | |
|---|---|---|---|
| 1.1 | Look at the table | Each title on one line, with its status (and "live data" where it has any) and a **+ tag** link below. Columns Owner, Reach, Opens, Updated (e.g. "5 min ago") and Activity (e.g. "v3 · 1 comment"). Nothing scrolls sideways. | ☐ |
| 1.2 | Switch the views **Mine**, **Shared with me**, **All I can see**, **All on instance** | Mine: artifacts you own: the seven demo artifacts, plus any "E2E …" leftovers from automated tests (ignore those). Shared with me: other people's artifacts you were given (few or none for the admin; see 1.7). All on instance: shown to admins only. | ☐ |
| 1.3 | Type `finance` into the search box | Only "Demo: Finance dashboard" remains. | ☐ |
| 1.4 | Clear the search. On "Demo: Public report" click **+ tag**, type `marketing`, press Enter | A `marketing` tag under the title, and **My tags** lists `marketing (1)`. | ☐ |
| 1.5 | In **My tags** click `marketing` | Only the Public report remains. Clicking **All** shows everything again. | ☐ |
| 1.6 | Reload the page (⌘R) | The last view and your tags are still there. | ☐ |
| 1.7 | In a private window, view as Bob (0.7), open http://localhost:8010/artifacts, view **Shared with me** | Bob sees artifacts shared with Sales or with everyone signed in. He does not see your `marketing` tag: tags are private to each person. | ☐ |
| 1.8 | Back as admin, look at Reach for "Artifacts — life situations" | "Signed-in · Everyone" (not "Private"). | ☐ |
| 1.9 | Still as Bob (1.7), in **Shared with me** click **Watch** on any row | The first time a small dialog asks where changes go: pick **My agent** (or **Create a watcher agent** if Bob has none) or **A URL**, click **Watch this artifact**. The button turns to **Watching ✓**. | ☐ |
| 1.10 | Click **Watch** on a second row | No dialog this time: it reuses the channel from 1.9 (marked **Default** on http://localhost:8010/me/artifact-watches). | ☐ |
| 1.11 | Click the **Watching** filter next to "Has live data" | Only the two watched artifacts remain. Click **Watching ✓** on one: it goes back to **Watch**. | ☐ |
| 1.12 | Open one of them | Its section is **Watch this artifact**, offering **New version** and **New comment** (who read it is for the owner's webhooks only). Your own artifacts have a **Webhooks** section instead, and no Watch button in the list. | ☐ |

## 2. The artifact page: versions and comparing them

Open this guide's artifact page: {{GUIDE_PAGE}}

| # | Do | You should see | |
|---|---|---|---|
| 2.1 | Look at the header | Top right: **Open ↗**, **Copy link**, **Share**, and a **⋯** (More actions) menu. | ☐ |
| 2.1a | Click **Share** | The page scrolls to **People & access**: the owner, the groups with their role (Reader / Commenter / Editor, one line each under the table), **Who can open the link**, **How others can contribute** (two lines), the two comment switches and the **Reader menu** — all on the page, one **Save access**. | ☐ |
| 2.2 | Click **Open ↗** | A new tab with this guide at `https://hub.localhost/p/…`. | ☐ |
| 2.3 | Back on the artifact page, in **Versions**, click **Compare with head** on an older version | A **Compare versions** window, with two version pickers and a count of changes (+x −y). | ☐ |
| 2.4 | Tab **Changes** | A line-by-line coloured diff: green added, red removed; unchanged stretches folded. | ☐ |
| 2.5 | Tab **Side by side** | Both versions rendered next to each other; the changed blocks are highlighted. If you see broken page icons instead, the certificate is not accepted: go back to 0.4. | ☐ |
| 2.6 | Change the versions in the pickers | The content switches. | ☐ |
| 2.7 | Close the window. In **Other links**, look at the rows | Links to the raw file and the review page, each with **Copy**. | ☐ |

## A. Finance dashboard: one shared set of numbers for a team

**Story.** Alice runs the weekly finance review. She wants one dashboard that everyone in
Finance and Leadership opens and sees *the same numbers*, without each of them needing access
to the raw sales table. The numbers are computed under a technical account the admin set up,
and stored.

| Question | Answer |
|---|---|
| Who owns it | you, the admin (`dev@localhost`), who ran the seed |
| Who can open it, and why | Finance and Leadership (it is shared with those two groups), and you (admins can open everything). Bob and Carol cannot: it is not shared with Sales. |
| Which account fetches its numbers | the technical account `artifacts-demo`, once per refresh; the result is stored and every reader sees it |
| What that account may serve | Finance and Leadership only |

| # | Do | You should see | |
|---|---|---|---|
| A.1 | Open the artifact page {{A_PAGE}} and scroll to **Data** | The card **Same data for everyone** is selected, with technical account "Artifacts demo" and "May serve readers in: Finance, Leadership". Below: **Refresh at most**, and a table of three queries, each with a row count and a refresh time (not "Not refreshed yet"). | ☐ |
| A.2 | Click **Open ↗** | The "Weekly finance review": four cards (Total revenue, Last 7 days, Deals closed, Average deal), bars by region, a daily revenue line, and on top "Data as of …" with a **Refresh** button. | ☐ |
| A.3 | Write down the EU figure | | ☐ |
| A.4 | In the terminal, raise EU sales by 15 % (command below) | It prints the new totals by region. | ☐ |
| A.5 | In the dashboard click **Refresh**, wait a few seconds | The EU bar grows by about 15 % and "Data as of" moves forward. | ☐ |
| A.6 | Click **Refresh** again at once | The button is grey, next to it "Next refresh possible at …": at most one refresh a minute. | ☐ |
| A.7 | Reload the page (⌘R) | Same numbers, same time. Reloading reads the stored numbers; it does not run the queries again. | ☐ |
| A.8 | Private window, view as Alice, open {{A_READER}} | Alice sees exactly your numbers. Her **Refresh** is grey (view-as is read-only). | ☐ |
| A.9 | Another private window, view as Bob, open the same link | Bob gets "no such publication": it is not shared with Sales. | ☐ |
| A.10 | Put the data back (command below), then **Refresh** after a minute | The numbers return to the seeded values. | ☐ |

Command for A.4:

```bash
/Users/padak/github/agnes-the-ai-analyst/.venv/bin/python /Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/agnes-doc-services-integration-6e2d56/tests/e2e/publications/demo/simulate.py bump --region EU --pct 15
```

Command for A.10:

```bash
/Users/padak/github/agnes-the-ai-analyst/.venv/bin/python /Users/padak/github/agnes-the-ai-analyst/.claude/worktrees/agnes-doc-services-integration-6e2d56/tests/e2e/publications/demo/simulate.py reset
```

Optional: `simulate.py new-day` adds one day of sales (the daily line gets one more point after
a Refresh); `simulate.py show` prints the current totals.

## B. Sales rep view: everyone sees only their own numbers

**Story.** The sales manager wants one link for the whole team, but each rep may only see their
own deals. Nobody keeps a copy per rep: the queries run as the person reading, and the row
policy on the sales table filters them.

| Question | Answer |
|---|---|
| Who owns it | you, the admin |
| Who can open it, and why | Sales and Finance (shared with both), and you (admin) |
| Which account fetches its numbers | each reader's own account, when they open it ("Each reader sees their own") |
| What that account may serve | only what the reader may see themselves: a rep their own rows; Finance and the admin every row |

| # | Do | You should see | |
|---|---|---|---|
| B.1 | As admin, open {{B_PAGE}}, section **Data** | The card **Each reader sees their own** is selected. | ☐ |
| B.2 | Private window, view as Bob, open {{B_READER}} | "My sales — last four weeks" with Bob's rows only: every Rep is `bob@example.com`, every Region EU. On the very first open it can say "No data yet" for a moment, then fills in by itself. | ☐ |
| B.3 | Another private window, view as Carol, same link | Only `carol@example.com`, region NA. Her totals differ from Bob's. | ☐ |
| B.4 | Another private window, view as Alice, same link | Every rep and region (Finance may see all rows). | ☐ |
| B.5 | You, as admin, open the same link | Every row (admins bypass row policies). | ☐ |
| B.6 | **Taking access away.** Keep Bob's window open. As admin on {{B_PAGE}} in **People & access** click **Remove** on **Sales**, click **Save access**. In Bob's window click **Refresh**. | The refresh is refused with a request to reload the document. After a reload Bob gets "no such publication". | ☐ |
| B.7 | Restore the sharing: run the seed again (0.2) | | ☐ |

Optional, for engineers: while Bob has the page open, run `simulate.py requery` (a new version
with changed queries). Bob's **Refresh** is refused ("this data token predates a change to the
artifact's queries"); after a reload it works again.

## C. Public report: readable by anyone, numbers only for signed-in readers

**Story.** Marketing publishes a quarterly update with a public link. The text is for anyone;
the live panel must never show numbers to someone who is not signed in.

| Question | Answer |
|---|---|
| Who owns it | you, the admin |
| Who can open it, and why | anyone with the link, even without an account: it is **public**. (It is also shared with Sales, which only puts it in their "Shared with me" list.) |
| Which account fetches its numbers | the signed-in reader's own account. An anonymous visitor gets no numbers at all. |
| What that account may serve | only what that reader may see: Bob EU only, Alice every region |

| # | Do | You should see | |
|---|---|---|---|
| C.1 | Fresh private window, **no** view-as, open {{C_READER}} | "Q3 market update": the summary and outlook text read fine. The live panel says "Sign in to see the data"; the top line says live data is shown to signed-in readers only; no **Refresh** button. | ☐ |
| C.2 | In that window press ⌥⌘U (view source) and search for "For AI assistants" | A comment for AI tools at the top, with links to `/context` and `/llms.txt`. No sales numbers anywhere. | ☐ |
| C.3 | Private window, view as Bob, same link | The live panel shows EU only (Bob's own data). | ☐ |
| C.4 | Private window, view as Alice, same link | Every region. Alice needs no sharing: the public link is enough. | ☐ |
| C.5 | **Password.** As admin on {{C_PAGE}} open the **⋯** menu, **Set password**, enter `demo`, **Save** | The page now shows Password: Set. | ☐ |
| C.6 | You, as admin, open {{C_READER}} | The report opens **without** asking: owners, managers and admins never need the password. | ☐ |
| C.7 | Fresh private window (anonymous), open {{C_READER}} | A page asking for the password. A wrong password is refused; `demo` opens the report. | ☐ |
| C.8 | Remove it: **⋯** menu, **Clear password** (or run the seed) | Anonymous visitors read without a password again. | ☐ |

The password protects the **public link** only: it keeps out people who merely have the link.
Signed-in people who were given access to the artifact are not asked.

## D. Review with comments: a colleague and their assistant review a draft

**Story.** Pavel wrote a draft onboarding guide. Bob reviews it with his AI assistant: he
comments on a sentence on the review page, and his assistant sends **one document comment**
with the complete suggested text. Only Pavel (an Editor) publishes versions: he folds the
comments into v2 and marks each one **addressed in v2**. There are no proposed versions and
no guest invitations: someone outside Agnes can only *read* an artifact, through a public link
with an optional password (situation C).

| Question | Answer |
|---|---|
| Who owns it | you, the admin (playing Pavel) |
| Who can open it, and why | everyone signed in (Readers); Sales (Bob, Carol) are **Commenters** |
| Who may comment | Commenters and Editors only: "Anyone who can open it may comment" is **off** |
| Which account fetches its numbers | none: this document has no live data |

| # | Do | You should see | |
|---|---|---|---|
| D.1 | As admin open {{D_PAGE}}, section **People & access** | Sales with the role **Commenter**; "Anyone who can open it may comment" unticked; "Comments are visible to everyone" ticked. | ☐ |
| D.2 | Open the review page {{D_REVIEW}} as yourself, select a sentence, write a comment | The comment appears in the side list as a **passage** comment, status **open**. | ☐ |
| D.3 | Post a document comment the way an assistant would (command below) | `201` with `"kind":"document"`. It shows in the side list and in the **Comments** panel on {{D_PAGE}}. | ☐ |
| D.4 | On {{D_PAGE}} write a second document comment in **Write a document comment** | It appears in the Comments panel. | ☐ |
| D.5 | Publish a new version (the ⋯ menu or `agnes artifact update`), then in **Comments** click **Mark addressed in** v2 on the document comment | Its status becomes **addressed in v2**; the **Open** filter no longer lists it, **Addressed** does. | ☐ |
| D.6 | **Dismiss** the passage comment, then **Reopen** it | Dismissed, then open again. | ☐ |
| D.7 | Untick "Comments are visible to everyone", **Save access**, then view as Carol (0.7) and open the review page | Carol sees no comments from others (she sees only her own). Put it back with the seed (0.2). | ☐ |

Command for D.3 (the main origin authenticates as the admin in this dev stack; a real
assistant sends the same request with the user's personal access token):

```bash
curl -s -X POST http://localhost:8010/api/artifacts/{{D_ID}}/comments -H 'Content-Type: application/json' -d '{"title":"Review — round 1","body":"## Summary\n\nClear, but the first section is too long.\n\n## Suggested text\n\n# Partner onboarding guide\n\nA shorter first section."}'
```

With an AI assistant: give Claude Code the review link and ask it to "review this with me and
send our notes as one document comment". It reads `https://hub.localhost/context` (the
`comments` section) and posts the comment. A cloud AI (claude.ai, ChatGPT) cannot reach your
local `hub.localhost`; on a deployed instance it can.

## E. Access analytics and webhook: who read it, and telling another system

**Story.** HR publishes an announcement and needs to know it was read. The owner turns on reader
recording (readers are told, in the reader menu) and adds a webhook so their own tool hears
about reads, new versions and comments.

| Question | Answer |
|---|---|
| Who owns it | you, the admin |
| Who can open it, and why | everyone signed in (it is set to "everyone", not to specific groups) |
| Which account fetches its numbers | none: no live data |
| What that account may serve | not applicable |

| # | Do | You should see | |
|---|---|---|---|
| E.1 | As admin open {{E_PAGE}}, section **Access analytics** | **Record who opens this artifact** is ticked. | ☐ |
| E.2 | Private window, view as Bob, open {{E_READER}}. Then the same as Carol. | "New pricing goes live on October 1". The reader menu says that reads are recorded. | ☐ |
| E.3 | As admin reload {{E_PAGE}} | Tiles Total opens and Unique readers; the table lists **names**, Bob Sales and Carol Sales, with the version and time. No ids. | ☐ |
| E.4 | View as Bob and open it again within 15 minutes | The count does not go up: one read per reader every 15 minutes. | ☐ |
| E.5 | Section **Webhooks**: **Send to** stays on **A URL**; paste your webhook.site address (0.6) into **Receiver URL**, also tick **Read**, click **Add webhook** | The webhook appears in the list. A signing secret is shown once. Switching **Send to** to **My agent** instead lets your own agent get the same events. | ☐ |
| E.6 | Click **Send test** next to it | "Test delivered — HTTP 200 in … ms". webhook.site shows a request containing `"kinds":["test"]`. | ☐ |
| E.7 | View as Bob and open the announcement (or, as admin, add a comment) | Within a few seconds webhook.site shows `artifact.changed` with `"kinds":["read"]` (or `comment`). Only ids and a link, no content. | ☐ |
| E.8 | Try adding a webhook with `http://localhost:9999` | Refused: only public `https` addresses are accepted. | ☐ |

## F. Over-sharing guard: the technical account decides who may see its numbers

**Story.** The CFO's board pack takes its numbers from the same technical account as the Finance
dashboard. The admin approved that account to serve Finance and Leadership only. Someone tries
to share the board pack with Sales, which would hand Sales numbers they are not cleared for.

What you are testing is a **refusal**. Opening the board pack works normally for you and for
Alice, with real numbers. The refusal only appears when someone tries to widen who can read it.

| Question | Answer |
|---|---|
| Who owns it | you, the admin |
| Who can open it, and why | Finance and Leadership (shared with both), and you (admin). Not Sales. |
| Which account fetches its numbers | the technical account `artifacts-demo` ("Same data for everyone"); the seed runs the first refresh |
| What that account may serve | Finance and Leadership only. So the artifact may never be shared wider than that. |

| # | Do | You should see | |
|---|---|---|---|
| F.1 | Open {{F_READER}} | "Board pack — preliminary numbers" with four KPI cards, revenue by region, "Data as of …" and a **Refresh** button, plus the Demo note. | ☐ |
| F.2 | Open {{F_PAGE}}, section **Data** | **Same data for everyone**, account "Artifacts demo", two queries each with rows and a refresh time. | ☐ |
| F.3 | In **People & access** type **Sales** in the group search, click **Add group**, then **Save access** | The change is refused, in plain words (the technical account may not serve everyone the change would let in). Sharing stays Finance + Leadership. Nothing is silently narrowed or widened. | ☐ |
| F.4 | Reload the page. In **People & access** set **Who can open the link** to **Public link**, click **Save access** | Also refused: the account may not serve the whole internet. | ☐ |
| F.5 | Go to http://localhost:8010/admin/users, section **Service accounts**, row "Artifacts demo", click **Set audience**, tick **Sales**, **Save**. Repeat F.3. | Now the sharing is accepted. | ☐ |
| F.6 | Put everything back: run the seed (0.2) | Audience and sharing return to Finance + Leadership. | ☐ |

## G. A link any AI can use

**Goal.** Anyone can paste an artifact link to any AI, and the AI learns what to do with it.

| # | Do | You should see | |
|---|---|---|---|
| G.1 | In the terminal, fetch this guide as an AI without a sign-in would (command below) | Status `401` and Markdown starting with "# Sign in to read this artifact": how to get a personal token, how to send the link again, how to use MCP or the CLI. The title and content of the artifact are **not** shown. | ☐ |
| G.2 | Open {{GUIDE_READER}} in a fresh private window | A sign-in page with a button and a collapsible "For AI assistants" section, not a bare error. | ☐ |
| G.3 | Open https://hub.localhost/llms.txt | Instructions for AI tools: the three roles, reading, passage and document comments (only Editors publish versions), live data for signed-in readers only. | ☐ |

Command for G.1:

```bash
curl -sk -i {{GUIDE_READER}} | head -30
```

## H. Done: clean up

Run the seed (0.2) and close the private windows. If you changed the numbers, run
`simulate.py reset` (A.10).

---

## Why don't I see X?

- **I am admin and see every row, while the guide says "only their own".** Admins bypass row
  policies. To see a rep's view, use view-as (0.7).
- **I was not asked for the password.** Owners, managers and admins never are. The password
  protects the public link from people who only have the link: test it in a fresh private
  window (C.7).
- **Refresh or Comment is grey or refused (`view_as_read_only`).** You are in view-as,
  which is read-only by design. Do it as yourself, in a normal window.
- **"No such publication" for someone.** The artifact is not shared with any of their groups
  (and it is not public). That is the access check working, not a broken link.
- **"No data yet" on the Sales rep view.** The first open for a reader runs the queries as that
  reader; the panels fill in by themselves after a moment.
- **An artifact I own shows a refusal when I change sharing.** Only situation F does that, and
  only when the new audience is wider than the technical account may serve. Reading it is
  never refused for you.
- **Something is left over from an earlier test** (Sales unticked, Carol deactivated, Sales added
  to the audience, comments hidden). Run the seed again (0.2): it restores sharing,
  settings, users and the service account's audience. It does not reset
  the numbers: use `simulate.py reset` for that.
- **Everything is gone: empty data, "Data unavailable", tables missing.** The app container was
  recreated, which wipes its `/data` folder with the demo data. Run the seed again (0.2).
- **Broken frames in Side by side, or a certificate warning.** Accept the certificate once
  (0.4).
- **A cloud AI cannot open my link.** Your stack runs on your computer; claude.ai or ChatGPT
  cannot reach `hub.localhost`. Use Claude Code or `curl` locally.

## Good to know

- A dashboard can be refreshed at most once a minute here (the author chooses this), and at
  most 500 times a day for all readers together.
- Artifacts are never deleted by the seed. Tags, comments and webhooks you add stay until you
  remove them.
