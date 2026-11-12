# /admin/data-sources feature parity: Jinja → React

Rows the React port left open after the flip, restored from the deleted Jinja head
(`data_sources_extraction_observability.js`, removed in a656ddc2e0). Applies decision D10 and is
tracked in keboola/agnes-the-ai-analyst#3132 (parity audit 2026-11-02).

- [x] Running SharePoint crawl: "started {time} · {duration} elapsed · as of {checkpoint}" under the run's progress — `_extRunRowHtml` (React: the "Current crawl" fact in the Indexing section, `runClock`, which falls back to the status read time for a sharded crawl whose parent run carries no `elapsed_s`; audit row U27)
