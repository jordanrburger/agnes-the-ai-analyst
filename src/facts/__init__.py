"""Fact-graph logic that holds no connection to anything.

Everything in this package is PURE: it opens no database connection, makes
no network call and constructs no LLM client. The store lives in
``src/repositories/facts_pg.py``; this package holds the reasoning the
store and the operator tooling both need, so the number an audit reports
and the candidates ingest proposes can never come from two different
definitions of "these two names look like one entity".
"""
