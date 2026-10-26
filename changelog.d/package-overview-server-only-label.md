### Fixed

- A table that only exists on the server, such as a table an app writes, is now labelled "Server only" in a data package's overview instead of "Synced copy". Members can query it on the server; `agnes pull` does not download it.
