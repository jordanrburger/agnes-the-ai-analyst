### Internal
- The jobs queue's Postgres claim now has a race test that fails if
  `claim_next()` loses its `FOR UPDATE SKIP LOCKED`: three claimers on their
  own connections are held at commit until every other one has read, so a
  job claimed twice is caught on every run instead of by chance.
