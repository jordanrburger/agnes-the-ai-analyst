### Internal

- `token_warning` takes the same optional `now` as `token_expiry`, so its test no longer depends on the wall-clock date; the role-split auto-upgrade harness wrapper now prints the scenario it hung in when it times out.
