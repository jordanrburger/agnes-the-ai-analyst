### Added
- **Extraction can take a second look at what it left out.** With the
  `extraction_facts_coverage_second_pass` switch on and a spend cap set in
  `extraction.facts.coverage_second_pass_max_usd`, each document whose
  coverage manifest flags untied table rows or unheld amounts gets one more
  model call over only those lines, with the document's opening, the table
  header and the facts already kept for them. What it finds passes the same
  quote check and merges into the document's facts. An amount no attribute of
  its entity types could hold is recorded as an ontology-gap candidate
  instead. The cap is read at the start of every pass, calls are recorded and
  priced in the LLM call ledger and count toward the daily spend cap, and the
  run report shows the spend, the documents sent and the facts added.
