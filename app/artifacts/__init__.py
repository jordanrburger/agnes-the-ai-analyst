"""Publications — main-origin API, access control, and the reader host.

Storage-independent logic (Markdown build, diff, selectors, export, design
tokens) lives under ``src/artifacts/``; persistence is
``src/repositories/publications_pg.py`` and friends. This package holds the
FastAPI-facing side: authorization (``app/artifacts/access.py``), the
main-origin router, and the dedicated reader host.

Spec: docs/superpowers/specs/2026-09-15-publications-design.md
(product decisions #2502).
"""
