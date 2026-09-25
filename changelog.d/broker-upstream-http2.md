### Fixed
- **Chat no longer loses LLM calls to connect timeouts behind a NAT gateway
  that caps concurrent connections.** The LLM broker now talks HTTP/2 to its
  upstreams, so every concurrent completion to one provider is a stream on a
  single connection instead of a connection each. On an instance behind a NAT
  gateway that admits only ~32 concurrent new connections per VM, a burst of
  chat turns used to fail a large share of its calls with a 15 s
  `ConnectTimeout` (`engine_error … relay upstream connect timeout` in chat);
  the keep-alive pool alone did not prevent it. An upstream that does not
  offer HTTP/2 (a dispatcher over plain `http://`) keeps HTTP/1.1 through the
  same client automatically. Calls queued on a connection whose connect fails
  now fail together after one connect timeout, rather than re-dialling one
  after another.
