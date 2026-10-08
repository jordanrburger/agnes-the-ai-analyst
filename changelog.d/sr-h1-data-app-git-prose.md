### Fixed

- SR-H1: The chat agent is no longer told to mint a data-app git credential URL (which puts a 24-hour push token into the conversation) to clone or resume a data app; the `data_app_create`, `data_app_create_draft` and `data_app_git_credential` tool descriptions and the data-apps skill now point the sandbox at the credential-free git relay.
