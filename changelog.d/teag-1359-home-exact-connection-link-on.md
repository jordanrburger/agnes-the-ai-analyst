### Changed

- Home's link from a failed number to the exact source connection, and its **Connect your account** fix on pinned numbers, are now on for every instance: the `home_credential_connection_link` switch is removed, so an admin no longer turns anything on. The artifact data read always names the connection in `error_connection`, and `GET /api/page-data/home` no longer returns `credential_connection_link`.
