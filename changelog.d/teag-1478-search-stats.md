### Added
- **A meaning search on the artifact list now shows what it did.** Beside **Ranked by meaning**, a line says how
  many vectors the search compared, how fast, and how many top results a second AI model re-read; **How it worked**
  expands the steps. `GET /api/artifacts` carries the numbers as `search_stats`; the vector count covers the whole
  instance and is rounded down to two significant digits. Behind the `better_search` switch.
