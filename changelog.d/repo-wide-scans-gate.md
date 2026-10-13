### Internal

- Pull-request CI now runs the bare `duckdb.connect()` scan and the effective-document reader scan, so a change that breaks either is refused on its own PR instead of failing every merge-queue entry behind it.
