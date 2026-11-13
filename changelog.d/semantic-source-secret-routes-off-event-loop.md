### Internal
- The admin routes that store and drop a semantic source's vault-held git token run in
  the threadpool, so their repository and vault calls no longer block other requests.
