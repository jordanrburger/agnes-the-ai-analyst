### Internal
- **`scripts/dev/edge_proxy.py` stands in for a network edge in front of a local Agnes.** It rewrites the
  `Host` header, lets through only chosen path prefixes, can answer `302` to an access sign-in page unless
  named headers are sent, and prints every request with its status, so the paths a CLI command needs can
  be read off when testing a private instance behind a gateway.
  Chunked request bodies (large git fetches) are forwarded, an unreachable Agnes gets a `502`, headers named
  in `Connection` are dropped both ways, and logged URLs omit the query string.
