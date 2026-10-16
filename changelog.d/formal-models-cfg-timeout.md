### Internal
- The TLA+ model check gives each config its own time limit in CI and reports the config that ran over by name, instead of letting one model that never finishes run the whole job into its 30-minute timeout.
