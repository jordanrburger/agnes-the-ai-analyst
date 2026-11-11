### Fixed
- **Chat links to Agnes pages use the instance's public URL.** On an instance
  whose chat runs in Docker sandboxes, the assistant pointed people at the
  sandbox's internal address (for example `http://app:8000/admin`), which no
  browser can open. The workspace prompt now has `server.public_url` for every
  link a person sees; `server.url` stays the address the `agnes` CLI uses.
  With no public URL set, the prompt names the page instead of linking to the
  internal address.
