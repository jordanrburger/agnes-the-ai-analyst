"""On-instance conversation facet extraction (design 2026-09-14).

Everything in this package is PURE in one specific sense: it opens no
database connection, makes no network call, and constructs no LLM client. It
is not import-free of the LLM layer — ``extract.py`` imports
``connectors.llm.base.StructuredExtractor`` (a typing Protocol) and
``connectors.llm.exceptions.LLMError``, both of which are declarations rather
than machinery. The client itself arrives injected, so the whole extraction
path runs against a fake, and the two drivers (analyst JSONL, chat sessions)
share one definition of what a facet is.
"""
