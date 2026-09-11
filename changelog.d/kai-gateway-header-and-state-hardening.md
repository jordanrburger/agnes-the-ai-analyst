### Fixed
- **The kai-sandbox gateway no longer proxies `X-API-KEY` into a sandbox.** The
  data-plane proxy dropped `X-Access-Token` (it swaps in the container's own)
  but forwarded everything else, and the far end of that proxy is a container
  running the agent's own code. Nothing sends the shared gateway key on a
  data-plane call today — the E2B SDK puts it on control-plane calls only —
  which is exactly why the header is now dropped rather than relied on not to
  arrive.
- **A sandbox state file whose `id` is not its filename is ignored.** The
  record's id is used to build a filesystem path, so a file claiming
  `../../…` could have made `_forget` unlink outside the state directory. That
  directory lives in the `/data` volume several containers share, so the
  filename is now enforced as the id rather than assumed to match.
