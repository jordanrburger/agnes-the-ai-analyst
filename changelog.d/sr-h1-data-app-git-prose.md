### Fixed

- SR-H1: A native chat sandbox session no longer receives a data-app git push credential: `data_app_create_draft` and `data_app_git_credential` (REST and both MCP surfaces) mint nothing for a native chat sandbox caller and return the credential-free relay URL `$AGNES_SERVER_BASE/data-apps.git/<slug>` instead, so no 24-hour push token lands in the conversation transcript; the CLI and other clients keep the credential URL. The tool descriptions and the data-apps skill point the sandbox at the relay.
