### Fixed
- **The docker chat provider's orphan sweep no longer removes another
  instance's sandboxes.** Two Agnes instances on one Docker daemon that shared
  `chat.docker_network` each treated the other's stopped `agnes-chatsbx-*`
  containers as orphans. Every sandbox now carries an `agnes.instance` label,
  and the sweep removes only containers labelled with its own instance id.
  Sandboxes from before this release carry no label and are left alone, so
  remove those leftovers with `docker rm`. See `docs/cloud-chat.md` →
  *Docker provider* → *Limitations*.
- **A docker-provider boot that ignores its `chat:` config now says so.** The
  chat runtime reads `chat:` only from `${STATE_DIR}/instance.yaml`, not from
  the static `CONFIG_DIR/instance.yaml`. When that overlay has no `chat:`
  section, startup logs a warning naming the path, the defaults in effect and
  any ignored static `chat:` block.
