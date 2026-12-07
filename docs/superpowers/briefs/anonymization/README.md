# Brief: the "documents must be anonymized before they reach an LLM" constraint (Cuesta → Northwind)

Pre-reading for anyone deciding how Agnes handles document content. Consolidated 2026-09-25 from the call
transcripts, Slack, Linear, Drive and the repo. Companion to [`../sharepoint-acl/`](../sharepoint-acl/README.md).
[C] = customer said it, [K] = Keboola said or assumed it, [D] = decision. ✅ = quote re-checked in the raw
transcript or file.

## Why it matters

The claim under test: **"SharePoint document content must never reach a frontier-lab LLM un-anonymized."**

- **If true:** agents may only read redacted text, so Agnes must keep anonymized local copies of every document
  (as today: crawl → convert → anonymize → store markdown and chunks).
- **If false:** Agnes can read the original from SharePoint on demand and does not need to hold document copies
  at all (Jordan's original "we never copy documents into Agnes", 08-25; the 09-22 "grab for indexing, then
  delete" direction).

## Bottom line

1. **There is no primary source.** No contract text, DPA, legal opinion or written customer statement requiring it
   exists in any source we can reach (Slack, 12 transcripts, Linear, Drive, repo, infra repos).
2. **The only customer-sourced signal is about Northwind, and it is about training.** Jordan's NYC notes (08-18):
   "Northwind's contracts currently land on 'no AI training, full stop' — legal couldn't distinguish training from
   inference". The same notes add: "Actual risk is narrower: inference data is ephemeral… the real exposure is session
   logs and feedback loops." This is second-hand and not quoted from the contract.
3. **For Cuesta's own documents the customer explicitly said it is not a requirement.**
   - Zach, call 08-25 ✅: "a great cherry on top… a nice to have if we can include it, but it is not a requirement for
     this specific use case… don't get into the world of diligences where there's a lot more sensitivity"; Zach: "a
     secondary objective"; Leonard: "agreed".
   - Zach, call 08-26: a standalone demonstration "checks the box to say, 'Hey, we can sanitize things.'"
   - Leonard, Slack 08-27: "as a reminder this feature was a nice to have" (the _Private Equity folder is a
     candidate).
4. **The "before any LLM" wording is Keboola's.** The first written form is Zdeněk's own spec
   (`docs/superpowers/specs/2026-08-24-unstructured-corpus-intake-design.md` §4.1, commit `1c75c0c53`, 08-25 ✅):
   "Professional-services deployments commonly constrain what may reach an external LLM API at all… External
   models see redacted text only." It cites no source and is a generic industry assumption.
5. **The claim grew each time it was retold.** It went from "no training" to "no LLM contact at all", from
   "Northwind" to "Cuesta or Northwind", from "past deliverables / due diligence" to "every document, even local use",
   and from "our assumption" to "the lawyers' request".
6. **Observed practice contradicts a hard rule.**
   - Cuesta runs delivery agents "sitting in Bedrock" (Zach 08-26 ✅).
   - Cuesta staff use the SharePoint MCP with Claude Cowork (Jordan 09-23).
   - Early adopters use Claude, Gemini and Copilot (09-04 interviews).
   - Northwind has an OpenAI renewal in October 2026 (09-02 roadmap summary).
   - Keboola deliberately crawled Cuesta originals un-anonymized through hosted Haiku/Vertex (decision 09-02).
   - Agnes's own `llm` anonymization detector and OCR send the *raw* text to a hosted model *before* redaction.

## How the claim mutated (chronology)

| date | who | what | kind | source |
|---|---|---|---|---|
| 07-28 | Padák | For a different customer (CTP NDA): "anonymise their client's names and run the PoC without such strict NDA". Anonymization is already his standard way around NDA risk | [K] context | Slack #contracts_for_signature p1785244468216759 |
| 08-18 | Jordan's NYC notes | "Northwind's contracts… 'no AI training, full stop' — legal couldn't distinguish training from inference"; "inference data is ephemeral"; "company names and PII need to be masked before loading into the knowledge graph"; "for live deal prompts… redact before the prompt hits the LLM"; "Recommendation: be more proactive than the client on sanitization; don't wait for them to raise it" | [C] second-hand contract fact + [K] recommendations | #cuesta_nyc_meeting p1787061919830049 |
| 08-21 | Leonard email (via Pavel's brief) | Deliverable 3: "A process to anonymise/sanitise sensitive client documents (data-room materials, deliverables) into redacted versions; **Scout can recall both versions through Agnes**"; deliverable 4: "SharePoint documents (redacted and full)" | [C] asks for **both** versions; no ban on originals | Slack file F0BS4JH9X50 |
| 08-23 | Pavel's sprint brief §2b | Under the heading "Riley's jobs to be done — **OUR ASSUMPTIONS, not yet confirmed**… Treat every one as unverified": Riley "wants to defuse [lawyers] by showing that sensitive data is anonymised on local models"; "if this step calls Anthropic the argument collapses in front of his lawyers" | [K] hypothesis, labelled unverified | #tmp_cuesta_star p1787516296720149 |
| 08-24 | Zach, call ✅ | Avoid the tech due diligence workstream "because that's gonna necessitate the data sanitization piece" | [C] limits the need to due diligence data | transcript 08-24 L403 |
| 08-25 | Zach + Leonard, call ✅ | "cherry on top… not a requirement"; "secondary objective"; "agreed" | [C][D] | transcript 08-25 |
| 08-25 | Zdeněk, spec §4.1 ✅ | "External models see redacted text only" (cites no source) | [K] | commit 1c75c0c53 |
| 08-25 | Jordan, TCRD-178 | "they don't need it. Zach called it a cherry on top… If they understood the training-vs-inference difference they probably wouldn't be asking for it"; "a cached anonymized copy is a new copy of Northwind data sitting with us" | [K] | Linear |
| 08-26 | Zach, call | A standalone demo "checks the box"; not part of the proposal flow | [C] | transcript 08-26 L303 |
| 08-26 | Martin, TCRD-195 | Cuesta "asked several times and never got a well-structured answer" about how sanitization works | [C] curiosity, not a mandate | Linear |
| 08-26 | Martin, TCRD-194 | A one-pager for "when they're going to be asked by lawyers" | [K] anticipates *future* legal questions | Linear |
| 08-26 | Pavel, all-hands | "they have a lot of unstructured materials on SharePoint and we need to anonymize them etc etc" | [K] | Drive, all-hands notes |
| 08-27 | Leonard, Slack | "this feature was a nice to have"; maybe "only selective anonymization" | [C] | C0BSPF3L1CL p1787829455608099 |
| 08-27 | Martin → Cuesta, Q7 | Asks index-time vs by-role anonymization and MUST NOT vs SHOULD NOT | [K] question; **never answered** | C0BSPF3L1CL p1787818927643199 |
| 08-28 | Martin, recap | "Sanitization is the precondition of the due-diligence workstream… and **a stated Northwind security requirement**"; "a local model on an on-prem GPU, nothing sent to any third party" | [K] no source given | C0BS6H42SN5 p1787929463389859 |
| 08-28 | AI swimline standup | "Legal counsel confirmed the MSA supports storing anonymized usage metadata" — this is **Keboola's own MSA and Kai traces**, unrelated | likely source of confusion | Drive |
| 08-30 | Zdeněk, TCRD-178 | "anonymization is mandatory on customer data" (detection itself runs on Vertex) | [K] no source | Linear |
| 09-02 | Jordan | Wave 1 crawl of Cuesta's real SharePoint "Un-anonymized, as already decided Monday" | [D] | C0BS6H42SN5 p1788362626978899 |
| 09-02 | Zach, roadmap call | Before broad rollout: a service-delivery use case "built along with all of the sanitization and role-based access" | [C] an expected platform capability, not a legal rule | transcript 09-02 L247 |
| 09-22 | PR #2738 (Jordan) | Treats "no AI may read non-anonymized content" as "plausibly one for the customer's legal position rather than for this design" | [K] open | GitHub |
| 09-23 | Tomáš relaying Padák, #team-agnes | "based on a Questa or northwind lawyers request that the documents shall never reach an LLM not anonymized… Supposedly not even Questa employees can download a document from SharePoint and give it to the Claude cowork… We need to store the documents in their anonymized form" | [K] third-hand; Padák himself: "some of the claims might already be outdated", ask Michal Hruška | C0C1U1689K5 p1790172120544349 |
| 09-23 | Jordan, same thread | "This is 10000% not true. They're connecting to Sharepoint via the MCP right now… many of the statements so far are verifiably untrue… they haven't mentioned anonymization once"; Zdeněk: "I will make these decisions, but not blindly" | [K] | C0C1U1689K5 p1790176328273229 |

## What is actually established

| statement | status |
|---|---|
| Northwind's client contracts prohibit AI **training** on their data | reported second-hand (08-18), not verified, text never seen |
| Northwind's legal couldn't tell training from inference | reported second-hand (08-18) |
| Due diligence material is more sensitive | [C] Zach 08-24, 08-25 |
| Cuesta wants to *see* that sanitization exists and how it works | [C] 08-26, TCRD-195 |
| Cuesta wants redacted **and** full versions available | [C] Leonard 08-21 |
| Documents must never reach an LLM un-anonymized | **no source**; contradicted by practice |
| Cuesta employees may not give documents to Claude | **no source**; contradicted (MCP + Cowork) |
| Agnes must store anonymized copies | follows only from the unsourced claim above |

## Questions to put to the customer (named owners)

1. [Leonard, Zach → Riley / Northwind legal] What exactly does the Northwind clause say? Is it "no training" or "no
   processing by an AI provider"? Does it cover inference under zero-retention / no-training enterprise terms
   (Bedrock, Vertex, Anthropic commercial)?
2. [Zach] Which data is in scope: Northwind's clients' data, Cuesta's past deliverables, due-diligence data rooms,
   everything?
3. [Leonard] Is anonymization a gate for Northwind's rollout, or a capability to demonstrate? (So far it has been
   stated as the latter.)
4. [Riley] Pavel's 08-23 hypothesis about defusing the lawyers with anonymization on local models: is it true at
   all?
5. On the Keboola side, ask Michal Hruška whether Padák's version still stands, as Padák himself suggested.

## Current implementation (for reference)

A per-scope `anonymize` flag, HMAC-keyed pseudonymization, regex detector by default (chosen for cost) or an `llm`
detector (which sends raw text to the model), fail-closed. When the flag is on, only anonymized markdown and chunks
are stored. Cuesta's Wave 1 corpus was crawled **un-anonymized**. See [`docs/anonymization.md`](../../../anonymization.md)
and [`docs/sharepoint-extraction.md`](../../../sharepoint-extraction.md).

## Gaps

The Sep 16/17/22/24 calls exist only as Granola links (not accessible here). Zach's Responses.docx (Slack F0BT4CMLLEN)
could not be opened. The call transcripts in marketing-brain PR #119 were not accessible. We have never seen the
Northwind contract language.
