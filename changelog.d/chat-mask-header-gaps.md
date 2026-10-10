### Fixed

- Web chat now also masks credential headers in `curl -v` output (`> X-Order-Token: ...`, `< Set-Cookie: ...`), in `-H` / `--header` arguments of a command, and in `{name, value}` header pairs (HAR style) in tool results, tool arguments and approval cards, in the on-screen view and the copied transcript.
