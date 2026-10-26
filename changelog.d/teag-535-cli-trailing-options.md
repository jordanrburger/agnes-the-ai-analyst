### Fixed
- **`agnes schema`, `agnes search`, `agnes explore` and `agnes admin ask` accept options
  after the argument.** `agnes schema <table> --json` and `agnes search <term> --json`
  stopped with "Missing argument" because each command was built as a command group,
  so a word after the argument was read as a subcommand. They are now plain commands
  like `agnes describe` and `agnes query`; names, arguments and options are unchanged.
