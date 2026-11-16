### Fixed

- A native chat whose plugins hold a file over 16 MiB no longer fails to start for good: the limits on plugin files copied into a session are now the `chat.marketplace_delivery` settings (`max_file_bytes`, `max_total_bytes`, `max_entries`) in server configuration, changeable without a restart, and plugin files are copied in chunks instead of being read whole into memory.
