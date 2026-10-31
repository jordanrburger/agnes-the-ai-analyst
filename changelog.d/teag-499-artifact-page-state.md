### Internal
- The Artifact detail page and Ask helpers (sharing, backing accounts, cadence choices, the reader menu, summary-AI availability, chat question limits, public links and the Ask target, redirect and refusal) moved from `app/web/router.py` to `app/web/artifact_page_state.py`; the Artifact page context, the Library state, the SPA shell and the Artifacts API import them from there.
