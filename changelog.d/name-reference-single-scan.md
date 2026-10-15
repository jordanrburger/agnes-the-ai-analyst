### Fixed

- Queries on an instance with many registered tables no longer spend most of their time checking which tables a statement names: the statement is scanned once instead of once per registered table, which on a few hundred remote tables made every query hold the server's interpreter for up to seconds and stalled unrelated requests.
