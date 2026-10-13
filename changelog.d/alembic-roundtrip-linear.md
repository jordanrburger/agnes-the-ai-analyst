### Internal
- The pairwise Alembic round-trip test is one linear walk over the migration chain instead of one empty-to-N upgrade per revision, and the schema snapshot it compares uses bulk reflection; the same 279 revision pairs are checked, and every failing pair is reported together.
