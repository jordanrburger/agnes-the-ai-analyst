### Changed
- **BREAKING** A hosted data app's container now runs on its own bridge with no default
  route, instead of sharing one with `apps-runner` — the process that holds the Docker
  socket — and with every chat sandbox. Its outbound internet traffic goes through a
  dedicated egress proxy that allows any host, so no app loses internet access. An
  allowlist can
  never reopen the cloud metadata endpoints or the private ranges the proxy denies, so the
  Docker-socket sidecar stays unreachable whatever it is set to. Hosted apps reach the
  Agnes API exactly as before, bounded by the same token path allowlist as today.
- A hosted app's container now carries a healthcheck, and readiness is read from it rather
  than probed over the network. `apps-runner` no longer shares a bridge with any app it
  starts — it reaches them through the Docker socket and opens no socket to one — which is
  what made the isolation above possible. An app moves to the new bridge when its container is
  recreated — a deploy, or a wake that redeploys. A paused app is unpaused rather than
  recreated, so it keeps its old bridge until it is redeployed. A VM replacement takes every
  container with it, so nothing survives it on the old bridge; an in-place upgrade restarts
  compose services only and leaves existing app containers where they were. Either way the
  socket-holding sidecar is off both bridges.

### Fixed
- The apps-runner now creates an app's network with `internal` set, and refuses to start an
  app on an existing same-named network that is not internal. Creating it as a plain bridge
  would have handed the container the open egress the isolation exists to remove.

### Internal
- The egress allowlist accepts a bare `*` entry meaning "any host". It widens only the
  hostname check: the metadata endpoints and, under `EGRESS_BLOCK_PRIVATE`, the loopback,
  RFC1918, CGNAT and IPv6-ULA ranges stay denied.
- The data-app egress allowlist is static (any host) and deliberately not configurable
  yet: a value only reachable by editing `.env` on the host by hand is not a knob a fleet
  instance has, and wiring a real one is a decision of its own rather than a rider on a
  security fix.
