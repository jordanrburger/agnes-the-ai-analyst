# Artifacts — user test guide

Fifteen situations, one test artifact each. Every situation says who you are, what to do and
what you should see. They are independent: do them in any order.

Every test artifact opens with a light-blue **Test note** box. It says in one sentence what the
artifact shows and who should open it. It is not part of the document.

> In the published guide every link below points at this stack. In the file
> `LIFE_SITUATIONS.md` they are `{{...}}` placeholders that the seed fills in.

## Before you start

- **Main app:** http://localhost:8010. In this test stack the browser is always signed in as
  the admin `dev@localhost`.
- **Reader host:** artifacts are read on `https://hub.localhost`. The certificate is a local test
  one: the first time, choose **Advanced → Proceed to hub.localhost**.
- **Being someone else:** Admin → Access → **By person**, pick the person, **View a page as
  them**. Do it in a private window, one per person. The session is read-only: you see what
  they see, but you cannot comment or change anything as them.
- **Being nobody:** open the reader link in a fresh private window without viewing as anyone.

The people: **Alice** (Finance), **Bob** (Sales, EU), **Carol** (Sales, NA), **Dan**
(Leadership). The technical account **artifacts-demo** serves shared live data to Finance and
Leadership. **Review assistant** is the identity an AI assistant writes its comments under.

---

## 1. A dashboard with the same numbers for everyone

[Artifact page]({{P01_PAGE}}) · [Reader link]({{P01_READER}})

1. As yourself, open the reader link. KPI cards, *Revenue by region* and *Daily revenue* show
   numbers, with "Data as of …" above them.
2. Press **Refresh**, then again at once: the second time the button is disabled until the
   next allowed refresh.
3. View as **Dan** (Leadership, Reader): the same numbers and time. No comment option.
4. View as **Alice** (Finance, Commenter): same numbers; she may comment.
5. View as **Bob** (Sales): the link says the artifact does not exist.
6. On the artifact page open **Data**: each query's name expands to its SQL (Editors only).

## 2. A report where each reader sees their own data

[Artifact page]({{P02_PAGE}}) · [Reader link]({{P02_READER}})

1. View as **Bob**: *Latest deals* lists only `bob@example.com` rows, region EU.
2. View as **Carol**: only her rows, region NA.
3. As yourself (or as Alice): every rep and region.
4. On the artifact page open **Data**: the panel *Security check for per-reader data* says
   "Approved — readers see their own data." and "Checked by admin:… — Local demo stack: no LLM
   configured, approved by the seed". This stack has no model for the automatic check, so every
   per-reader version waits for an Admin; the seed approved this one with that reason.

## 3. A public report

[Artifact page]({{P03_PAGE}}) · [Reader link]({{P03_READER}})

1. Open the reader link in a private window: the text reads; the live panel says "Sign in to
   see the data" and there is no Refresh button.
2. As yourself: the panel shows revenue for every region.

## 4. A public link with a password

[Artifact page]({{P04_PAGE}}) · [Reader link]({{P04_READER}})

1. Open the reader link in a private window: you are asked for a password.
2. A wrong password is refused; `{{PASSWORD}}` opens the price sheet.
3. As yourself (owner) you are never asked.

## 5. A review with comments

[Artifact page]({{P05_PAGE}}) · [Review page]({{P05_REVIEW}})

Alice is an Editor, Bob and Carol are Commenters, Dan is a Reader. Only Commenters and Editors
may comment; everyone who can open it sees the comments.

1. On the artifact page open **Comments**: "2 open · 1 addressed · 1 dismissed". Open shows
   Alice's question and the assistant's document comment.
2. **Show full comment** on the assistant's comment: a full Markdown suggestion with a table.
3. Switch the filter to **Addressed** (Bob's workspace comment, addressed in v2), **Dismissed**
   (his NDA question) and **All** (four).
4. On the review page select a sentence and add a passage comment.
5. Mark the assistant's comment addressed in **v2**, then reopen it.
6. View as **Dan** (Reader): he sees the comments, but there is no comment box and no
   moderation button.

## 6. Comments only editors see

[Artifact page]({{P06_PAGE}}) · [Review page]({{P06_REVIEW}})

"Comments are visible to everyone who can open it" is **off** here.

1. As yourself: three comments (Bob, Carol, the assistant).
2. View as **Bob**: only his own comment. As **Carol**: only hers.
3. View as **Dan** (Reader): no comments at all.
4. View as **Alice** (Editor): all three.

## 7. Watch an artifact someone shared with you

[Artifact page]({{P07_PAGE}}) · [Reader link]({{P07_READER}})

Alice owns this travel policy; everyone may read it.

1. In the artifacts list (**All I can see**) open **Filter** → **Owner** → *Alice Finance*: only the
   travel policy. It is not under **Sent to me**, because Alice shared it with everyone.
2. Select it, choose **Open details page** and expand **Watch this artifact** (the same form
   sits behind **Watch** on its card in the list). As an Admin you get Watch here, not
   Webhooks: webhooks belong to the owner.
   **Create a watcher agent** creates the agent "Artifact watcher" with its instruction filled
   in, selects it and links to it in the agent builder. Then press **Watch this artifact**.
3. The **Watching** filter now lists it.
4. Ask for a new version (`simulate.py new-version`): your agent writes you a short note about
   the change (the bell icon, top right).

## 8. Your own artifact: access analytics and a webhook

[Artifact page]({{P08_PAGE}}) · [Reader link]({{P08_READER}})

1. On the artifact page open **Access analytics**: recording on, 2 opens, Bob and Carol with
   the version they read.
2. Open **Webhooks**, paste a public https address (for example from https://webhook.site),
   press **Send test**: the delivery arrives there. Then **Add webhook**. Back in the artifacts
   list it is under **My work**.
3. A local `http://` address is refused: webhooks go only to public https addresses.

## 9. The over-sharing guard

[Artifact page]({{P09_PAGE}}) · [Reader link]({{P09_READER}})

The numbers come from the technical account, allowed for Finance and Leadership only.

1. **Share** with **Sales** and save: refused, sharing stays as it was.
2. Make the link public: refused too.

## 10. Company knowledge, marked Final

[Artifact page]({{P10_PAGE}}) · [Reader link]({{P10_READER}})

1. The artifact page shows **Final** under **Lifecycle**, and the author's summary with
   keywords.
2. No one can comment on a Final artifact.
3. Switch it back to **Draft** under **Lifecycle**, then to **Final** again.
4. Under Lifecycle a *Coming soon* note offers adding a Final artifact to the Library as
   company knowledge; its link opens **Report a problem** with the text filled in, to collect
   what you would need. The feature itself does not exist yet.

## 11. A long history

[Artifact page]({{P11_PAGE}}) · [Reader link]({{P11_READER}})

1. **Versions** lists seven; v2 to v7 each carry a note saying what changed.
2. **Compare with head** on v1, then switch to side by side: changed passages are highlighted
   and both sides scroll together (the **Scroll both versions together** box turns it off).
3. Compare v5 with the head: fewer changes.

## 12. An exchange with an agent

[Artifact page]({{P12_PAGE}}) · [Reader link]({{P12_READER}})

1. Version 1 is the owner's session result; the assistant answered with a document comment
   holding its cohort check; version 2 adds that finding.
2. The comment is *Addressed in v2*. Compare v1 with v2 to see what changed.

## 13. A private draft

[Artifact page]({{P13_PAGE}}) · [Reader link]({{P13_READER}})

1. The artifact page: *People & access* says "Not shared with any group yet"; *Who sees what*
   says **Only you**.
2. View as **Alice**: the artifact is not in her list and its page is not found.

## 14. Per-reader data held by the security check

[Artifact page]({{P15_PAGE}}) · [Reader link]({{P15_READER}})

Each reader should see their own deals, but the page's button would put those rows into a link
to another site. The automatic scan finds that without any model and holds the data. Sales are
Readers, Alice (Finance) is an Editor.

1. View as **Bob**: instead of "Data as of …" the page says "Live data is held: the security
   check flagged this version. The owner has been told why."; no numbers, no Refresh. The reader
   menu (**?**) says the same under *Live data*.
2. As yourself: the same. The hold applies to every reader, Admins included.
3. On the artifact page open **Data**: "Held — the check found a way this version's script could
   send readers' data off the page.", checked by the scan, and the finding: where
   (`inline script #1 …`) and why (`location.href = with a computed value (…) in code that reads
   the live-data helper`).
4. View as **Alice** (Editor): she sees the finding but gets neither **Re-run check** nor
   **Approve anyway**. An Editor may re-run only a check that failed or never ran; for a flagged
   version the API refuses it (`403 code_review_rerun_forbidden`). The way out is a new version,
   or an Admin.
5. As yourself (Admin): write a reason and press **Approve anyway**: "Approved — readers see
   their own data." with your reason. View as **Bob**: his own deals appear.
6. Write a reason and press **Revoke approval**: "Held until an Admin approves this version.";
   Bob is held again. (The seed puts the scan's verdict back.)

## 15. An author not approved for per-reader data

[Artifact page]({{P16_PAGE}}) · [Reader link]({{P16_READER}})

Alice owns this page and published its current version. She is not in the group **Artifact
live-data authors**, so no reader gets data, although an Admin approved the code. Sales are
Readers. It is not in your *All I can see* list (it is Alice's, shared with Sales only); as an
Admin you find it under **All on instance**.

1. View as **Bob**: "Live data is held: the author of this version is not approved for
   per-reader data."
2. On the artifact page open **Data**: the code check is approved (the seed's reason), but the
   author line says "Held: the author of v2 is not approved for per-reader data — an Admin adds
   them to the “Artifact live-data authors” group in Admin → Access."
3. Admin → Access → **Artifact live-data authors** → *People in this group* → search `alice` →
   **Add**.
4. View as **Bob** again: his own deals appear. Nothing else changed.
5. Remove Alice from the group again: Bob is held again at once. (The seed also leaves her out.)

## Also try

- **Trash:** the artifacts list, view **Trash**: *Test 14 — In the trash*. Restore it from its
  actions menu; it comes back as a Draft.
- **Search and filters:** search "policy"; under **Filter**, pick the tag `live-data` or `review`,
  or **Data** → *Live data*; switch between **My work**, **Sent to me** and **All I can see**, and
  between grid and list under **Display**.

## Reporting a problem

Note the situation number and step, what you did, what you expected and what you saw instead.
A screenshot helps. This guide itself: [page]({{GUIDE_PAGE}}) · [reader]({{GUIDE_READER}}).
