# 20 — Build the common-word gate

Type: build
Status: open
Blocked by: legal clearing wordfreq's licence

## What to build

Jordan ruled on 13 Nov that organisations match against the whole CRM account table through a common-word gate
([ticket 02](02-declared-and-record-evidence-trust.md), [ticket 05](05-entity-resolution-across-sources.md)). This ticket
builds that gate in `src/organisation_list.py`.

Today `OrganisationIndex._match_at` drops every one-word core unless the word has a capital inside it, such as "HubSpot"
(`_name_shaped`). The gate replaces that test: a one-word core links when the matched word is capitalised in the text and is
not a common word. A word is common at or above Zipf 3.0 in English or Czech, from wordfreq. Everything else in #6833's rule stays,
including `MIN_CORE_CHARS = 4`, the `exact_core` match and the review list for names two rows match.

On `origin/main` the rule runs over skills and memory (`src/record_route.py`, `_collect_organisations`). Artifact mentions of
organisations (ticket 10, order item 3) are the next slice and use this gate, so they wait for it too.

## Before the first line

- **Legal clears the licence.** wordfreq's data is CC BY-SA 4.0 and includes a part under Twitter's developer terms. Ask
  whether a word list derived from it can ship on-prem. Leipzig is the fallback only if legal clears it and not wordfreq.
- **How it ships** is decided with that answer: the `wordfreq` package as a dependency, or a derived list of common words
  committed to the repository. Either way it works offline, so on-prem gets the same gate.
- **Rollout switch.** `graph_record_organisations` is off by default and on nowhere, so the gate can sit behind it rather than
  a new switch. A reviewer confirms that under rule 19.

## How to verify

Rerun the read-only measurement of 12 Nov (TEAG-1870) against the built code: about 930 artifact links at 98.7% right and 36
skill and memory links with none wrong, from ticket 02's table. Then the live leak check, as before turning
`graph_record_organisations` on anywhere (ticket 10).

## Not in scope

The own-text gate. It stays in ticket 02 as the option if legal turns down both lists.
