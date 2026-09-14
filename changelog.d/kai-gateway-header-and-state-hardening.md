### Fixed
- **The kai-sandbox gateway no longer proxies `X-API-KEY` into a sandbox.** The
  data-plane proxy dropped `X-Access-Token` (it swaps in the container's own)
  but forwarded everything else, and the far end of that proxy is a container
  running the agent's own code. Nothing sends the shared gateway key on a
  data-plane call today — the E2B SDK puts it on control-plane calls only —
  which is exactly why the header is now dropped rather than relied on not to
  arrive.
- **A sandbox state file whose `id` is not its filename is refused and moved
  aside.** The record's id is used to build a filesystem path, so a file
  claiming `../../…` could have made `_forget` unlink outside the state
  directory. That directory lives in the `/data` volume several containers
  share, so the filename is now enforced as the id rather than assumed to
  match. A file that cannot be loaded — unreadable JSON included — is renamed
  to `.json.invalid` rather than left in place: the sweep reads "a state file
  exists" as "a record addresses this container", so a refused file would
  otherwise keep its container off the sweep for good.
- **A record may only address the container this gateway started for that
  sandbox.** Recovery compared the live container's id with the one the state
  file named, which answers "is this the one the file named" — not "is this
  ours". The container's `agnes.kai-sandbox`, `…id` and `…scope` labels, fixed
  at create and unchangeable after, are now checked before the gateway
  hydrates, pauses, removes or proxies to it. A container that fails the check
  is let go of, never touched.
