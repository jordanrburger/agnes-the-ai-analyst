### Internal
- The Library collection and file page state (`resolve_library_file`, `file_page_state`, `file_graph_state`, `readable_collection_by_slug`, `collection_page_state`, `collection_facts_state` and the Facts summary cache) moved from `app/web/router.py` to `app/web/library_state.py`; the library JSON APIs and the SPA shell import it from there.
