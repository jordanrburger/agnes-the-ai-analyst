### Fixed

- Muting a semantic-layer check for a domain that does not exist (for example a typo such as `domain:metircs`) is now refused with `400 unknown_domain` naming the six coverage domains, in the API, `agnes admin semantic mute` and the MCP `mute_semantic_check` tool. Before, the mute was stored, listed as active and silenced nothing.
