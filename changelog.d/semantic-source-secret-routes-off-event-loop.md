### Internal
- The admin routes that store and drop a semantic source's vault-held git token run in
  the threadpool, so their repository and vault calls no longer block other requests, and
  they take a per-source lock so one request cannot erase a token another just stored.
