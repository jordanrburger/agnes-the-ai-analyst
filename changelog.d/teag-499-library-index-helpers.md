### Internal
- The Library index helpers (fetch and facet limits, catalog-card builders, entity facet token, readable-semantic-model check, byte formatter) moved from `app/web/router.py` to `app/web/library_index.py`; the Library model, the stack API and the collection API import them from there, and the facet spec, folder peek and facts-repo probe straight from `app/library_page.py`.
