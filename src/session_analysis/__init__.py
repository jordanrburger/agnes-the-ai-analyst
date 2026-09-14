"""On-instance conversation facet extraction (design 2026-09-14).

Everything in this package is PURE: no database handle, no HTTP client, no
LLM SDK. The LLM arrives as an injected ``connectors.llm.StructuredExtractor``
so the whole extraction path is testable with a fake, and so the two drivers
(analyst JSONL, chat sessions) share one definition of what a facet is.
"""
