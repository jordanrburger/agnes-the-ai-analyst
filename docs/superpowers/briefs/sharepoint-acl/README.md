# Brief: SharePoint permissions for the knowledge graph (Cuesta → Northwind)

Pre-reading for anyone picking up the goal "the knowledge graph must not surface knowledge a user cannot access in
SharePoint". Consolidated 2026-09-25 from the code, the call transcripts, Slack, Linear and Drive.
Evidence and full chronology: [`requirement-origin.md`](requirement-origin.md). Implementation reference:
[`docs/sharepoint-acl-current-implementation.md`](../../../sharepoint-acl-current-implementation.md). Instance and config
state: [`instance-state.md`](instance-state.md).

---

## 1. The goal, in one paragraph

Agnes indexes SharePoint documents into chunks and a fact graph that agents answer from. Cuesta wants users to be
unable to open, summarize or *deduce* information that comes from documents they cannot open in SharePoint, while
knowing that something exists (a folder, an entity) is acceptable. Cuesta calls this the target state, and it is
not testable on its own tenant. What Cuesta actually needs is a mechanism it can show to Northwind and Northwind's
clients, where permissions are real and granular.

## 2. Who is who

| person | side | role in this topic |
|---|---|---|
| Leonard Kang | Cuesta | project manager; raised document access first (08-27); "governance within FTE will become important" (future) |
| Zach Papin | Cuesta | AI lead; first used "mirror"; the firmest statement of the principle (08-31); "prove the mechanism, relevant for Northwind" |
| Dylan | Cuesta IT | owns Entra/SharePoint; would grant Graph consent; the (second-hand) source of the 09-15 "prove security" push |
| Marcus Wong | Cuesta | wrote the clearest requirement (09-15): emulate Microsoft permissions, federate via Entra |
| Riley | Cuesta CEO | sign-off on the "existence visible, content not deducible" rule (never recorded) |
| Zdeněk Šrotýř | Keboola | built the connector, mirroring and zones; ratified MUST NOT |
| Jordan Burger | Keboola | "Dylan artifact" (permissions framework), PR #2738 delegated Graph/ADR; says nothing is decided |
| Martin Lepka | Keboola | project lead; asked Q7 of the customer; pushed to phase 2 |
| Ondřej | Keboola | SSO; V0 "Entra user = reads all of scope"; ACL research (pre- vs post-filter) |
| Max | Keboola | Agnes groups/roles (Principals, Everyone) |

## 3. What the customer actually said (verbatim, sourced)

| # | when / where | quote | reading |
|---|---|---|---|
| C1 | 08-21 Leonard email (via Pavel's brief) | "Agnes deployed with working governance: access controls for people and agents, structured and unstructured data." | generic |
| C2 | 08-27 call, Leonard | "…for documents that they're trying to access, that should be governed by… Microsoft, right?" | document access, via Microsoft |
| C3 | 08-27 call, Zach | "every user that is a Cuesta employee has an Entra ID and SharePoint access that we can mirror" | first "mirror"; a fact plus a hope |
| C4 | 08-27 call, Leonard | "Leonard has access to customer and HR, Zach only has access to customer, Zach would not be able to know any context inside of HR" | **site-level** separation; "the problem only comes… at a folder permission level" |
| C5 | 08-31 call, Zach | "she shouldn't be able to say 'what's Zach Papin's bonus rate'… back into… deduce things… I don't care if Shan can see that there is a folder that says compensation data" | **no content, no deduction; existence OK** |
| C6 | 08-31 call, Zach | "In theory, that is how we would like to set it up for future steady state… we'll check with Riley on this to get final sign-off" | target state, not signed off |
| C7 | 08-31 Slack, Dylan | "all you'll need Agnes to care about is whether the person is in the Cuesta HQ: FTE group" | today: one group check is enough |
| C8 | 09-01 call, Leonard | "a single group full-time employee that has access to everything inside of 00 customers… not gonna be able to test at a file permission level" | untestable at Cuesta |
| C9 | 09-01 call, Zach | "more relevant when we get to a company the size of Northwind… we need to prove that it works and feel comfortable with the mechanisms" | the real driver is Northwind |
| C10 | 09-02 call, Zach | role-based access is a must-have "before we… roll this out more broadly" | a gate before rollout |
| C11 | 09-15 Slack, Marcus Wong | "emulate, as closely as possible, the permissions a user has natively in the Microsoft ecosystem… federate through your existing Entra / Microsoft permissioning rather than create a separate permissions model in Agnes" | the clearest ask; points to federation, not a copy |
| C12 | 09-15 Slack, Dylan | "we should test that a user can't walk around the knowledge graph" | an acceptance test |
| C13 | 09-16 notes (Jordan) | Cuesta "isn't security-sensitive for themselves; concern is client-facing"; deliverable = a framework ("show our work") | scope of the deliverable |

The customer never said "MUST NOT vs SHOULD NOT"; Q7 (08-27) went unanswered on mirroring.

## 4. Candidate requirements (derived — confirm before building)

| id | requirement | from | confidence |
|---|---|---|---|
| R1 | A user can't retrieve the content of a document they can't open in SharePoint, through any Agnes surface (chat, MCP, search, preview, download, `agnes pull`) | C2, C5, C11 | high (principle) |
| R2 | A user can't *derive* facts from such a document through the graph (answers, summaries, aggregations, comparisons) | C5, C12 | high (principle); the hard part |
| R3 | Knowing that an entity or folder *exists* may be allowed | C5, 09-17 notes | medium, Riley's sign-off pending |
| R4 | The permission source of truth is Microsoft (Entra/SharePoint), not a separately maintained Agnes model | C2, C11 | medium–high |
| R5 | Granularity must cover what Northwind uses: sites per service offering, folders, individual users ("sharing is done at user level") | C4, C9, 09-16 notes | medium; Northwind's setup is unknown |
| R6 | The mechanism must be demonstrable and testable (a leak matrix, "can't walk around the graph") | C9, C12, eval workbook "one leak ends the program" | high |
| R7 | Structured data follows the same principle (Power BI / Snowflake parity) | 09-16 Leonard; TEAG-89/161 | separate workstream |
| — | Revocation window, contractors/guests, sharing links | — | **never discussed with the customer** |

## 5. Customer environment facts

- **Cuesta:** 00_Customers is a Teams private channel. One Entra group, "Cuesta HQ: FTE", sees everything in it;
  contractors are added per folder. HR/compensation data sits on a different site (and the real compensation data
  is off SharePoint entirely). About 282k files are indexed as one collection.
- **Cuesta sign-in:** Agnes users sign in through the `sso` (Entra OIDC) provider. The connector app has
  `Sites.Selected` with **Read** only, so no consent exists for FullControl or `GroupMember.Read.All`.
- **Northwind:** about 800 clients; "different sites per service offering and more sensitivity"; each client has its
  own security setup, and a security scoping meeting is required before a rollout (Leonard 09-01).

## 6. Where the implementation stands against the candidate requirements

| req | today |
|---|---|
| R1 | Only as coarse as the collection. Cuesta scopes are `manual` and granted to Principals/Everyone. `mirrored` exists, but only the scope root plus broken-inheritance folders are mirrored; unique-permission files are *excluded* rather than restricted. |
| R2 | Claims are filtered per collection. Entity attributes come from readable claims only. Aliases can outlive their source. |
| R3 | The build hides entity existence (404, alias gating), the opposite of the 09-17 model (TEAG-90). There is no switch for it. |
| R4 | Mirroring is a *copy* refreshed every 4 h (worst case about 76 h), matched by email. Federation/delegated access is only a design (PR #2738). |
| R5 | User-level ad-hoc sharing and sharing links are not honored. Site groups only when mapped. |
| R6 | `scripts/leak_matrix.py` exists. Nothing has been run against a mirrored scope at Cuesta. |
| R7 | Out of scope here (TEAG-89 / TEAG-161). |

## 7. Decisions still open (named owner in brackets where one is known)

1. Is "existence visible, content not deducible" the rule? [Riley / Zach]
2. Copy the ACLs into Agnes (pre-filter) vs enforce at retrieval via delegated Graph (federation)? Both are live in
   the notes (09-16 vs 09-22). [Keboola: Zdeněk / Jordan]
3. Does Agnes store document text at all? This interacts with anonymization — see [`../anonymization/`](../anonymization/README.md).
4. The acceptable revocation window. [customer — never asked]
5. What the deliverable is: a working mechanism on a Northwind-like test tenant, or the framework/"Dylan artifact"?
   [Jordan / Zach]
6. A test setup: Cuesta can't exercise per-file ACLs, so we need a tenant/library with real permission variety.

## 8. Things people believe that are not (quite) true

- "Cuesta required mirroring from NYC": the NYC notes only mention masking.
- "The customer ratified MUST NOT": Keboola ratified it internally, and Q7 went unanswered.
- "Mirroring is on / just landed" (08-31): the code landed, but every scope is `manual` (09-16 spreadsheet).
- "Turning on `sharepoint.enabled` enables it": it is already on at Cuesta and does nothing until a scope is
  `mirrored` and Graph consent exists.
- "The Graph delta carries ACL changes": not as used; there's no `deltashowsharingchanges`.
- "Audience classes give two detail levels": the built-in extraction never tags claims.
- The 08-27 generated summary's "Strategic Decision on Security: governed by Entra ID": that was tentative in the
  spoken call.

## 9. Sources

Transcripts: agnes.keboola.systems collection `cuesta-daily-sync-transcripts` (08-27 L547–635; 08-31 L157–247;
09-01 L351–433; 09-02 roadmap L243–247). Slack: C0BSPF3L1CL p1787818927643199 (Q7), p1788188874418999 /
p1788193467490669 (Dylan), p1789506783261559 (Marcus/Dylan 09-15); C0BS6H42SN5 p1789551146220219 (09-16),
p1789651822147379 (09-17), p1790082507467859 (09-22). Linear: TCRD-178, TCRD-196, TCRD-239, TCRD-323, TEAG-6,
TEAG-89, TEAG-90. Repo: docs/superpowers/specs/2026-08-28-sharepoint-acl-mirroring-design.md,
plans/2026-08-31-sharepoint-per-file-acl-fidelity.md; PR #2738.
