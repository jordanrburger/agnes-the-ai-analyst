### Internal
- The TLA+ model check runs each spec directory as its own parallel job and gives each config a time limit, reporting a config that runs over by name, instead of checking every model in one job that ran past its 30-minute timeout.
