### Fixed
- **`chat.provider: docker` works on an instance that has a domain.** Every
  chat turn on such a VM died with `API Error: Connection dropped
  (ECONNRESET)` and the sandbox log said `Temporary failure in name
  resolution`: the sandbox rails resolved `SERVER_URL` first, which on a
  domain instance is the *public* origin, and under the secure default
  `chat.docker_egress_mode: none` the sandbox's only network is an
  `internal` Docker bridge with no route off the host and no external DNS —
  it can neither resolve nor reach its own public hostname. The combination
  `chat_provider = "docker"` + `domain` was unusable as shipped, and the only
  known fix (comment out `SERVER_URL`, add `AGNES_INTERNAL_URL`, move the
  public origin to `server.public_url`) was a hand edit that a VM recreate
  wiped. Three changes close it, and none of them asks an operator to give up
  their public origin:
  - The rails resolution is now **provider-aware** (`sandbox_rails_url()` in
    `app/chat/config.py`, still reachable as `agnes_server_url()`). For
    `docker` — a container on this host — `AGNES_INTERNAL_URL` wins over
    `SERVER_URL`, which is what that variable has always existed for and what
    nothing else reads. For the embedded `kai-agent` engine, whose sandbox is
    a remote microVM egressing from the public internet and unable to resolve
    a compose service name, `SERVER_URL` keeps winning. One environment, two
    correct answers. `public_base_url()` (OAuth redirects, magic links, the
    MCP issuer) is untouched.
  - Boot **refuses** instead of warning when the rails host resolves to a
    public address and `docker_egress_mode` is `none` — a healthy instance
    whose first turn fails is worse than a refusal naming the fix. The
    refusal asks DNS rather than trusting the lexical "is this container
    reachable" rule that decides `NO_PROXY` entries: that one reads every
    dotted non-IP name as public, and Docker's embedded DNS resolves network
    aliases, which may contain dots — so an operator whose Agnes is attached
    to the sandbox network as `agnes.internal` keeps a working instance. A
    host that cannot be resolved at all is a warning, never a refusal.
    `allowlist` stays a warning throughout (its dual-homed proxy can reach a
    public host once it is in `EGRESS_ALLOW_HOSTS`) and `open` is unaffected.
    The gate resolves the URL through the same function the sandbox env does,
    so it can never judge a URL other than the one that ships.
  - The `customer-instance` module writes `AGNES_INTERNAL_URL=http://app:8000`
    into `/opt/agnes/.env` when `chat_provider = "docker"`, derived from the
    compose file the module itself deploys — so a module-built VM is no longer
    stuck behind a `.env` heredoc it cannot influence. An operator-edited
    value in the existing file still wins, exactly like `SERVER_URL`. No new
    module variable: the value is fully determined, so there is nothing to
    choose. Consumed by a new `customer-instance` module tag.

  Details: [`docs/cloud-chat.md`](docs/cloud-chat.md) → *Prerequisites*, and
  [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) → *Public origin &
  data-rails URLs*.
