### Fixed

- Creating a personal access token on `/me/profile` now opens the collapsed "Personal Authentication Tokens" section and brings the one-time token and its Copy button into view, with a ready `agnes auth import-token --server …` command (server URL taken from the page) to sign the CLI in with it. `agnes auth import-token` now asks for the token without echoing it when `--token` is omitted, so the token stays out of the shell history; `--token` keeps working for scripts.
