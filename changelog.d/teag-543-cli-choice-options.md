### Fixed
- **CLI options with a fixed set of values list them in `--help` and reject a wrong value with a usage
  error again.** With a current Typer (0.26 or later, which a fresh `pip`/`uv` install of the CLI now
  gets), `agnes agent create|update --status`, the agent scope modes, `--graph-mode`,
  `agnes agent voice-settings --language`, `agnes admin wallet top --by`,
  `admin wallet notices --status`, `notice-settings --email`, `trend --basis`,
  `admin wallet access usage --group-by` and `agnes wallet access usage --group-by` showed
  `<function>` in help and ended a mistyped value with "internal CLI error (BadParameter)". They now
  show the allowed values and exit 2 with "Invalid value for '--x'". The same Typer change also made
  a mistyped answer to the `agnes auth login` profile prompt crash, and the Agnes app's built-in CLI
  ignore `--json` when it refuses a command it does not contain; both work again.
