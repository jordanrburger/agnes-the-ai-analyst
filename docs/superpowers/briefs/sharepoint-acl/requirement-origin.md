# Where "knowledge only for people with SharePoint access" came from (Cuesta)

Research 2026-09-25. Sources: 12 call transcripts (agnes.keboola.systems, collection
`cuesta-daily-sync-transcripts`, Aug 24 – Sep 4), Slack (#tmp_cuesta_star C0BS6H42SN5,
#out_keboola-cuesta-star C0BSPF3L1CL, #cuesta_nyc_meeting, #team-agnes), Linear (TCRD-*, TEAG-*),
repo specs under docs/superpowers, Google Drive Gemini notes.
[C] = customer said it, [K] = Keboola said/proposed it, [D] = decision. ✅ = quote re-checked in the raw transcript.

## Bottom line

1. **The customer did ask for it, but in principle, not as a mechanism.** The strongest customer statements:
   - Zach, call 2026-08-31 ✅: a user "shouldn't be able to say 'what's Zach Papin's bonus rate'" and must not be able
     to "back into" / "deduce" information from sources she can't open; seeing that a folder *exists* is fine. In the
     same breath: "In theory, that is how we would like to set it up for **future steady state**", and "we'll check
     with Riley on this to get final sign-off".
   - Marcus Wong (Cuesta), Slack 2026-09-15: "emulate, as closely as possible, the permissions a user has natively in
     the Microsoft ecosystem… **federate through your existing Entra / Microsoft permissioning rather than create a
     separate permissions model in Agnes**". He says it came from Dylan's (IT) feedback, "second hand".
   - Dylan, same thread: "test that a user can't walk around the knowledge graph… since the knowledge graph is
     everything and the RBAC is not".
2. **Copying SharePoint ACLs into Agnes ("mirroring") and the MUST NOT posture are Keboola's**, not the customer's:
   - TCRD-178 Q5 (Zdeněk, 08-25) first raises "walk SharePoint and learn who has access to what".
   - Q7 (MUST NOT vs SHOULD NOT; mirror folder permissions?) was put to Cuesta by Martin Lepka on 08-27. **Cuesta
     never answered the mirroring half** (Leonard answered only the anonymization half).
   - Build ordered at an internal canvas review on 08-28 ("musíme přidat to mirorování", owner unnamed). MUST NOT
     was "ratified" internally on 08-31 (TCRD-196 says by Zdeněk; the plan says "project owner").
   - Cuesta's own wording ("federate… rather than a separate permissions model") actually points *away* from
     mirroring, toward enforcement at retrieval/delegated access (compare PR #2738).
3. **Cuesta itself can't test or benefit from it.** 00_Customers is one flat "Cuesta HQ: FTE" group plus a Teams
   private channel (Leonard 09-01 ✅, Dylan 08-31). Zach 09-01 ✅: "it's not set up the right way with Cuesta… more
   relevant when we get to a company the size of Northwind… we need to prove that it works and feel comfortable with
   the mechanisms". Jordan's 09-16 notes: "Cuesta isn't security-sensitive for themselves; concern is client-facing";
   the requested deliverable is a framework ("show our work"). **The real driver is Northwind and its clients.**
4. **What "done" means has never been agreed.** It moved from mirror → pre-filter (09-16) → "entity existence is
   open to everyone, findings are restricted" (09-17, TEAG-90) → "sanitized public graph + SharePoint enforces
   access at retrieval" (09-22). Jordan (TEAG-6, 09-21): "I don't believe anything has been officially decided". The
   built system hides entity existence, the opposite of 09-17 (TEAG-90 comment).

## Chronology

| date | who | what | src |
|---|---|---|---|
| 08-18 | Jordan's NYC notes [C-fact] | Only masking/sanitization ("company names and PII masked before loading into the KG"); no ACLs. Jordan's later "requirement from Cuesta back in NYC" (Slack 09-23) is not supported by these notes | #cuesta_nyc_meeting p1787061919830049 |
| 08-21 | Leonard email (quoted in Pavel's brief) [C] | Deliverable 1: "Agnes deployed with working governance: access controls for people and agents, structured and unstructured data". Generic | Pavel's sprint brief (Slack file F0BS4JH9X50) |
| 08-23 | Pavel's brief [K] | Keboola hardens it: "zero permission leaks", persona leak matrix, associate = redacted / principal = full | same |
| 08-25 | TCRD-178 [K] | Q5 "walk SharePoint and learn who has access" vs admin-built packages; Jordan argues against mirroring ("identity-provider rabbit hole") | Linear |
| 08-26 | All-hands, Pavel [C, second-hand] | "Questa guys are saying… role level access very important for everything but… not September 9th" | Drive Gemini notes |
| 08-27 | Call: Leonard ✅ [C] | "we should also be testing the access… to the various documents… governed by… Microsoft?" (credits Zach "yesterday"; not in the 08-26 transcript) | transcript L547 |
| 08-27 | Call: Zach ✅ [C] | "every user… has an Entra ID and SharePoint access that we can **mirror**" (first use of the word). More worried about structured data | L563 |
| 08-27 | Call: Zach + Leonard ✅ [C] | Pay-band example (knowledge in the graph, not just the file). Leonard: HR is a separate site (00HR) → "Zach would not be able to know any context inside of HR"; "problem only comes… at a folder permission level" | L585–595 |
| 08-27 | Call: Zdeněk ✅ [K] | First "not possible now with our architecture", then proposes Entra auth "propagate this account into knowledge graph" | L549, L599 |
| 08-27 | Call: Martin [K] | Skip sensitive/HR folders for the demo so there's no per-file/folder challenge | L615–619 |
| 08-27 | Slack internal, Tomáš [D] | Graph = "public knowledge" for the demo, no ACLs (TCRD-178); ACLs → TCRD-196 phase 2 | C0BS6H42SN5 p1787818442028719 |
| 08-27 | Slack shared, Martin → Leonard/Zach [K] | Q7: "should Agnes mirror SharePoint folder permissions…? I would go with the simpler way for the demo and add this as feature for phase 2". **Mirroring half never answered** | C0BSPF3L1CL p1787818927643199 |
| 08-27 | Eval workbook (customer side, owner Zach/Shan) [C] | "A4 governance gate = 100%… One leak ends the program"; access leak count = 0. Persona-based (principal/associate), not SharePoint parity | quoted in fact-graph spec §14 |
| 08-28 | Call: Leonard [C] | Add a section "on how the document access with the Entra ID will work? Because that was a lot of questions from IT" | transcript L218 |
| 08-28 | TCRD-239 [C] | Customer plan: create groups in Entra, see them in Agnes, manage grants against them (group grants, not mirroring) | Linear |
| 08-28 | Internal canvas review [D, K] | "musíme přidat to mirorování" → mirroring spec (PR #1743); Q7 "still unanswered… with the customer" | docs/superpowers/specs/2026-08-28-sharepoint-acl-mirroring-design.md |
| 08-30/31 | Plans [K] | Built behind a flag, `must_not` default; per-file fidelity/zones; MUST NOT "ratified" internally | plans 2026-08-30, 2026-08-31; TCRD-196 |
| 08-31 | Call: Zach ✅ [C] | The strongest statement (see bottom line 1); "future steady state", Riley sign-off pending. Jordan: "big difference between not knowing and not seeing" | transcript L167–193 |
| 08-31 | Slack SSO thread: Dylan [C-fact] | Access = Entra groups + Teams membership; 00_Customers = Teams private channel; "User access is already controlled, so I'm not following why the app would also need to check"; "all you'll need Agnes to care about is whether the person is in the Cuesta HQ: FTE group" | C0BSPF3L1CL p1788188874418999, p1788193467490669 |
| 08-31 | Slack: Leonard [C] | "future state… only a select group of FTE would have access to compensation data/contracts… governance within FTE will become important"; each client will have different security setups | p1788193078167199 |
| 08-31 | Slack: Ondřej / Zdeněk [D] | V0 = "User from Cuesta Entra ID = can read all files in the current scope"; "we don't need the mirroring now" | p1788205054325079, C0BS6H42SN5 p1788194844832589 |
| 09-01 | Call: Leonard, Zach ✅ [C-fact, D] | Single FTE group sees everything → "not gonna be able to test at a file permission level"; Zach: prove the mechanism, relevant for Northwind; Leonard: a per-client security scoping meeting is needed before Northwind | L351, L407–433 |
| 09-02 | Roadmap call, Zach [C] | Role-based access is a must-have "before we… roll this out more broadly" | transcript L243–247 |
| 09-11 | Slack, Leonard [C] | "We should start to go into details about security /permissions" (after the demo) | p1789082545596589 |
| 09-15 | Slack, Marcus Wong + Dylan [C] | "emulate… Microsoft permissions… federate through Entra rather than a separate model"; "can't walk around the knowledge graph"; Leonard: "a perspective on security before approaching the Northwinds" | p1789506783261559 |
| 09-16 | Jordan's call notes [D] | Pre-filter, ACLs copied per document at ingest; Cuesta shares at user level; "not security-sensitive for themselves"; deliverable = framework | C0BS6H42SN5 p1789551146220219 |
| 09-16 | RBAC answers xlsx [K-fact] | "Agnes is NOT consulting SharePoint ACLs today"; 388 manual scopes; collection granted to Everyone; 12 secure folders possibly over-shared | Slack file F0C3C74A5LY |
| 09-17 | Call notes [D?] | Entity existence/metadata open to all; findings/content only with SharePoint access → TEAG-90; TEAG-89 for Snowflake | p1789651822147379 |
| 09-22 | Call notes [D?] | "public 'sanitized' knowledge graph… SharePoint as source of truth… rely on SharePoint permissions at retrieval"; "SharePoint mirroring is new requirement" | p1790082507467859 |
| 09-22+ | PR #2738 (Jordan) [K] | ADR: enforce against mirrored permissions + delegated Graph; motivation is internal ("Agnes stores no document content") | GitHub |

## Contradictions to resolve

- **Where it started:** Jordan says it came from NYC; the NYC notes don't show it. The first customer statement is the
  generic governance deliverable on 08-21, and the first SharePoint-specific one is the 08-27 call.
- **Dylan:** on 08-31 "user access is already controlled"; by 09-15 he's the source of "prove security".
- **Stored or not?** 08-26/08-27 "the word-for-word text still lives in SharePoint". 09-03 Jordan: chunks are stored
  in Agnes collections. The 09-22 notes are back to "SharePoint as source of truth".
- **Visibility:** 08-31 (Zach) and 09-17 are fine with entity/folder existence being visible, but the build hides it.
- **MUST NOT:** ratified internally; the customer never answered Q7.
- **Leonard's asks:** TEAG-6 reads them as SharePoint mirroring; Monika's audit reads them as structured-data RLS
  (TEAG-161, Power BI parity).
- **Architecture:** two approaches are live at once: pre-filter on ACLs stored in Agnes (09-16) vs enforcement at
  retrieval in SharePoint (09-22).

## Still undecided

Riley's sign-off on "existence visible, content not deducible"; storing documents vs not; granularity (site / folder /
file / user-level ad-hoc sharing); revocation window; contractors, guests and sharing links; the "Dylan artifact"
(permissions framework, outstanding as of 09-22); the per-client security scoping for Northwind.

## Gaps in the sources

- The 09-16, 09-17 and 09-22 calls exist only as Granola links plus Jordan's notes. The Granola connector isn't
  authenticated in this session.
- Leonard's original 08-21 email (only quoted in Pavel's brief); Dylan's original feedback to Zach.
- The transcript archive `Cuesta-Daily-Syncs-…zip` can't be downloaded (415). By name it covers the same dates.
- Drive: no customer-call transcript after 09-04. One unidentified 19 GB phone video, `IMG_3390.MOV` (dated 08-20,
  i.e. the NYC week): https://drive.google.com/file/d/1PhqPXMEa7kZpont7H1pkddWAdjdgoGAM/view. Might be the NYC
  session; not analysable from here.
