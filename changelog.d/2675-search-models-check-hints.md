### Changed
- **`agnes admin search-models check` says what to do about a failed call.** A failed part now carries a hint:
  put the model server on the host allowlist, store or replace the API key, fix the route in the address, check that
  the server runs, or fix the answer shape. The same `hint` is in `GET /api/admin/search/check`.
